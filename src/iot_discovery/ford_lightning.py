"""Read-only Ford F-150 Lightning status through Ford's FordConnect Query API.

Nothing here can lock, unlock, start or otherwise command the truck: the client
only ever sends GET requests to the data API, plus the OAuth token requests
needed to keep the sign-in alive.

Everything private stays in ``<data dir>/ford/`` (git-ignored):

* ``credentials.json`` holds the developer app's client id, client secret and
  redirect URL. Environment variables or systemd credentials override it.
* ``tokens.json`` holds the access and refresh tokens written by
  ``scripts/ford_link.py`` and refreshed by the poller.

Ford's FordConnect Query documentation sits behind a developer sign-in, so the
default endpoints below come from working open-source clients (evcc, the
Home Assistant FordConnect Query integration and others). Each one can be
overridden with an environment variable if Ford's portal shows a different one.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

DEFAULT_AUTH_URL = "https://api.vehicle.ford.com/fcon-public/v1/auth/init"
# FordConnect Query uses the B2C authorization policy for both grants.
DEFAULT_TOKEN_URL = "https://api.vehicle.ford.com/dah2vb2cprod.onmicrosoft.com/oauth2/v2.0/token?p=B2C_1A_FCON_AUTHORIZE"
DEFAULT_API_BASE = "https://api.vehicle.ford.com/fcon-query/v1"
DEFAULT_REDIRECT_URI = "http://localhost/fordconnect"

DEFAULT_POLL_SECONDS = 300.0
MIN_POLL_SECONDS = 120.0
MAX_BACKOFF_SECONDS = 3600.0
MIN_TELEMETRY_FRESH_SECONDS = 900.0
MAX_CLOCK_SKEW_SECONDS = 60.0
NOT_LINKED_RECHECK_SECONDS = 60.0
TOKEN_EARLY_REFRESH_SECONDS = 90.0
REQUEST_TIMEOUT_SECONDS = 20.0
MAX_RESPONSE_BYTES = 1024 * 1024

KM_TO_MI = 0.621371
KPA_TO_PSI = 0.145038

CREDENTIALS_NAME = "credentials.json"
TOKENS_NAME = "tokens.json"


class FordAuthError(Exception):
    """The sign-in no longer works and the truck has to be linked again."""


class FordLinkChanged(FordAuthError):
    """The local linkage changed while a request was in flight."""


class FordRateLimited(Exception):
    def __init__(self, retry_after: float | None) -> None:
        super().__init__("Ford asked us to slow down")
        self.retry_after = retry_after


class FordApiError(Exception):
    """Ford answered with an error we can retry later."""


# ---------------------------------------------------------------------------
# Configuration and stored secrets
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FordConfig:
    client_id: str = ""
    client_secret: str = ""
    redirect_uri: str = DEFAULT_REDIRECT_URI
    auth_url: str = DEFAULT_AUTH_URL
    token_url: str = DEFAULT_TOKEN_URL
    api_base: str = DEFAULT_API_BASE
    source: str = "none"

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)


def ford_dir(data_dir: Path) -> Path:
    return data_dir / "ford"


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        if path.stat().st_size > 64 * 1024:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def write_private_json(path: Path, payload: dict[str, Any]) -> None:
    """Write a JSON file readable only by its owner, replacing it atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _secret_file(name: str) -> str:
    base = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    if not base:
        return ""
    try:
        return (Path(base) / name).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def load_config(data_dir: Path) -> FordConfig:
    """Resolve credentials: systemd credentials, then env vars, then the data file."""
    stored = _read_json(ford_dir(data_dir) / CREDENTIALS_NAME) or {}
    env = os.environ

    def pick(systemd_name: str, env_name: str, key: str) -> tuple[str, str]:
        value = _secret_file(systemd_name)
        if value:
            return value, "systemd_credentials"
        value = env.get(env_name, "").strip()
        if value:
            return value, "environment"
        value = stored.get(key, "")
        if isinstance(value, str) and value.strip():
            return value.strip(), "file"
        return "", "none"

    client_id, id_source = pick("ford_client_id", "IOT_DISCOVERY_FORD_CLIENT_ID", "client_id")
    client_secret, secret_source = pick("ford_client_secret", "IOT_DISCOVERY_FORD_CLIENT_SECRET", "client_secret")
    redirect_uri, _ = pick("ford_redirect_uri", "IOT_DISCOVERY_FORD_REDIRECT_URI", "redirect_uri")
    sources = {id_source, secret_source} - {"none"}
    return FordConfig(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri or DEFAULT_REDIRECT_URI,
        auth_url=env.get("IOT_DISCOVERY_FORD_AUTH_URL", "").strip() or DEFAULT_AUTH_URL,
        token_url=env.get("IOT_DISCOVERY_FORD_TOKEN_URL", "").strip() or DEFAULT_TOKEN_URL,
        api_base=(env.get("IOT_DISCOVERY_FORD_API_BASE", "").strip() or DEFAULT_API_BASE).rstrip("/"),
        source="+".join(sorted(sources)) if sources else "none",
    )


def poll_interval() -> float:
    raw = os.environ.get("IOT_DISCOVERY_FORD_POLL_INTERVAL", "").strip()
    try:
        value = float(raw) if raw else DEFAULT_POLL_SECONDS
    except ValueError:
        value = DEFAULT_POLL_SECONDS
    if not math.isfinite(value):
        value = DEFAULT_POLL_SECONDS
    return max(MIN_POLL_SECONDS, value)


@dataclass
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: float

    def needs_refresh(self, now: float) -> bool:
        return not self.access_token or now >= self.expires_at - TOKEN_EARLY_REFRESH_SECONDS

    @classmethod
    def from_token_response(cls, payload: dict[str, Any], now: float, previous_refresh: str = "") -> "Tokens":
        access = payload.get("access_token")
        if not isinstance(access, str) or not access:
            raise FordAuthError("Ford's token answer had no access token")
        refresh = payload.get("refresh_token")
        if not isinstance(refresh, str) or not refresh:
            refresh = previous_refresh
        if not refresh:
            raise FordAuthError("Ford's token answer had no refresh token")
        expires_in = payload.get("expires_in")
        try:
            seconds = float(expires_in)
        except (TypeError, ValueError):
            seconds = 1200.0
        return cls(access_token=access, refresh_token=refresh, expires_at=now + max(60.0, seconds))

    def to_json(self) -> dict[str, Any]:
        return {"access_token": self.access_token, "refresh_token": self.refresh_token, "expires_at": self.expires_at}


def load_tokens(data_dir: Path) -> Tokens | None:
    stored = _read_json(ford_dir(data_dir) / TOKENS_NAME)
    if not stored:
        return None
    refresh = stored.get("refresh_token")
    if not isinstance(refresh, str) or not refresh:
        return None
    access = stored.get("access_token") if isinstance(stored.get("access_token"), str) else ""
    try:
        expires_at = float(stored.get("expires_at", 0))
    except (TypeError, ValueError):
        expires_at = 0.0
    return Tokens(access_token=access or "", refresh_token=refresh, expires_at=expires_at)


@contextmanager
def _token_lock(data_dir: Path):
    """Serialize token writes/unlink across the Linux appliance and CLI."""
    import fcntl

    folder = ford_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(folder / ".tokens.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def save_tokens(data_dir: Path, tokens: Tokens) -> None:
    with _token_lock(data_dir):
        write_private_json(ford_dir(data_dir) / TOKENS_NAME, tokens.to_json())


def forget_tokens(data_dir: Path) -> None:
    """Unlink locally; an older in-flight refresh cannot recreate the token file."""
    with _token_lock(data_dir):
        (ford_dir(data_dir) / TOKENS_NAME).unlink(missing_ok=True)


def replace_tokens(data_dir: Path, expected: Tokens, tokens: Tokens) -> None:
    with _token_lock(data_dir):
        if load_tokens(data_dir) != expected:
            raise FordLinkChanged("Ford linkage changed during token refresh")
        write_private_json(ford_dir(data_dir) / TOKENS_NAME, tokens.to_json())


# ---------------------------------------------------------------------------
# OAuth helpers (used by scripts/ford_link.py)
# ---------------------------------------------------------------------------


def authorize_url(config: FordConfig, state: str) -> str:
    query = urlencode({
        "client_id": config.client_id,
        "response_type": "code",
        "redirect_uri": config.redirect_uri,
        "scope": f"{config.client_id} openid offline_access",
        "state": state,
    })
    separator = "&" if "?" in config.auth_url else "?"
    return f"{config.auth_url}{separator}{query}"


def code_from_redirect(redirected: str, expected_state: str) -> str:
    """Pull the one-time code out of the address the browser landed on."""
    text = redirected.strip()
    params = parse_qs(urlsplit(text).query) if "?" in text else parse_qs(text)
    if "error" in params:
        detail = params.get("error_description", params["error"])[0]
        raise FordAuthError(f"Ford did not link the truck: {detail[:200]}")
    state = params.get("state", [""])[0]
    if expected_state and state != expected_state:
        raise FordAuthError("That address belongs to a different sign-in attempt. Start again.")
    code = params.get("code", [""])[0]
    if not code:
        raise FordAuthError("No code= in that address. Copy the whole address from the browser bar.")
    return code


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------


@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeError, ValueError):
            return None


Transport = Callable[..., Awaitable[HttpResponse]]


async def httpx_transport(method: str, url: str, *, headers: dict[str, str], data: dict[str, str] | None = None) -> HttpResponse:
    import httpx

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=False) as client:
        async with client.stream(method, url, headers=headers, data=data) as response:
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > MAX_RESPONSE_BYTES:
                    raise FordApiError("Ford's answer was unexpectedly large")
                chunks.append(chunk)
            return HttpResponse(
                status=response.status_code,
                headers={key.lower(): value for key, value in response.headers.items()},
                body=b"".join(chunks),
            )


def _retry_after(headers: dict[str, str]) -> float | None:
    raw = headers.get("retry-after", "").strip()
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


class FordClient:
    """Token-aware, GET-only FordConnect Query client."""

    def __init__(self, config: FordConfig, data_dir: Path, transport: Transport | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.config = config
        self.data_dir = data_dir
        self.transport = transport or httpx_transport
        self.clock = clock
        self.tokens = load_tokens(data_dir)

    async def _token_request(self, form: dict[str, str]) -> dict[str, Any]:
        body = {"client_id": self.config.client_id, "client_secret": self.config.client_secret, **form}
        response = await self.transport(
            "POST", self.config.token_url,
            headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            data=body,
        )
        payload = response.json()
        if response.status == 429:
            raise FordRateLimited(_retry_after(response.headers))
        if response.status in (400, 401, 403):
            error = payload.get("error") if isinstance(payload, dict) else None
            raise FordAuthError(f"Ford refused the sign-in ({error or response.status})")
        if response.status >= 400 or not isinstance(payload, dict):
            raise FordApiError(f"Ford's sign-in service answered {response.status}")
        return payload

    async def exchange_code(self, code: str) -> Tokens:
        payload = await self._token_request({
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.config.redirect_uri,
        })
        self.tokens = Tokens.from_token_response(payload, self.clock())
        save_tokens(self.data_dir, self.tokens)
        return self.tokens

    def _require_current_link(self) -> Tokens:
        if self.tokens is None or load_tokens(self.data_dir) != self.tokens:
            raise FordLinkChanged("Ford linkage has changed or was removed")
        return self.tokens

    async def refresh(self) -> Tokens:
        previous = self._require_current_link()
        payload = await self._token_request({
            "grant_type": "refresh_token",
            "refresh_token": previous.refresh_token,
        })
        updated = Tokens.from_token_response(payload, self.clock(), previous.refresh_token)
        replace_tokens(self.data_dir, previous, updated)
        self.tokens = updated
        return updated

    async def _get(self, path: str) -> Any:
        if self._require_current_link().needs_refresh(self.clock()):
            await self.refresh()
        for attempt in range(2):
            current = self._require_current_link()
            response = await self.transport(
                "GET", f"{self.config.api_base}/{path.lstrip('/')}",
                headers={"Accept": "application/json", "Authorization": f"Bearer {current.access_token}"},
            )
            self._require_current_link()  # discard a response after unlink/relink
            if response.status == 401 and attempt == 0:
                await self.refresh()
                continue
            if response.status == 429:
                raise FordRateLimited(_retry_after(response.headers))
            if response.status in (401, 403):
                raise FordAuthError(f"Ford refused the data request ({response.status})")
            if response.status >= 400:
                raise FordApiError(f"Ford's data service answered {response.status}")
            payload = response.json()
            if payload is None:
                raise FordApiError("Ford's answer was not JSON")
            return payload
        raise FordAuthError("Ford refused the data request after a fresh sign-in")

    async def garage(self) -> Any:
        return await self._get("garage")

    async def telemetry(self) -> Any:
        return await self._get("telemetry")


# ---------------------------------------------------------------------------
# Turning Ford's metrics into page-ready values
# ---------------------------------------------------------------------------

CHARGE_LABELS = {
    "IN_PROGRESS": "Charging",
    "CHARGING": "Charging",
    "CHARGING_AC": "Charging",
    "CHARGING_DC": "Fast charging",
    "COMPLETED": "Charge complete",
    "CHARGE_COMPLETE": "Charge complete",
    "FULLY_CHARGED": "Charge complete",
    "NOT_READY": "Not charging",
    "NOT_CHARGING": "Not charging",
    "STOPPED": "Stopped",
    "PAUSED": "Paused",
    "SCHEDULED": "Scheduled",
    "CHARGE_SCHEDULED": "Scheduled",
    "WAITING": "Waiting to charge",
    "FAULT": "Charging fault",
    "CHARGER_FAULT": "Charging fault",
    "EVSE_FAULT": "Charging fault",
}
CHARGING_ACTIVE = {"IN_PROGRESS", "CHARGING", "CHARGING_AC", "CHARGING_DC"}
CHARGING_FAULT = {"FAULT", "CHARGER_FAULT", "EVSE_FAULT"}
WHEELS = ("FRONT_LEFT", "FRONT_RIGHT", "REAR_LEFT", "REAR_RIGHT")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _entries(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        return [raw]
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    return []


def _first(metrics: dict[str, Any], *names: str) -> dict[str, Any] | None:
    for name in names:
        entries = _entries(metrics.get(name))
        if entries:
            return entries[0]
    return None


def _value(metrics: dict[str, Any], *names: str) -> Any:
    entry = _first(metrics, *names)
    return entry.get("value") if entry else None


def _updated(entry: dict[str, Any] | None) -> str | None:
    if not entry:
        return None
    for key in ("updateTime", "updatedTime", "timestamp"):
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value[:40]
    return None


def _tag(entry: dict[str, Any], *keys: str) -> str:
    tags = entry.get("tags") if isinstance(entry.get("tags"), dict) else {}
    for key in keys:
        value = entry.get(key, tags.get(key))
        if isinstance(value, str) and value:
            return value.upper()
    return ""


def _code(value: Any) -> str:
    return value.strip().upper().replace(" ", "_") if isinstance(value, str) else ""


def _round(value: float | None, digits: int = 0) -> float | int | None:
    if value is None:
        return None
    return round(value) if digits == 0 else round(value, digits)


def _friendly(code: str) -> str:
    return code.replace("_", " ").capitalize() if code else ""


def _lock_state(metrics: dict[str, Any]) -> dict[str, Any]:
    entries = _entries(metrics.get("doorLockStatus"))
    values: list[str] = []
    for entry in entries:
        door = _tag(entry, "vehicleDoor", "door")
        value = _code(entry.get("value"))
        if not value:
            continue
        if door in ("ALL_DOORS", ""):
            values.insert(0, value)
        else:
            values.append(value)
    if not values:
        return {"state": "unknown", "label": "Unknown"}
    if all(value in ("LOCKED", "DOUBLE_LOCKED") for value in values):
        return {"state": "locked", "label": "Locked", "updated": _updated(entries[0])}
    if any(value == "UNLOCKED" for value in values):
        return {"state": "unlocked", "label": "Unlocked", "updated": _updated(entries[0])}
    return {"state": "unknown", "label": _friendly(values[0]), "updated": _updated(entries[0])}


def _open_doors(metrics: dict[str, Any]) -> list[str]:
    opened: list[str] = []
    for entry in _entries(metrics.get("doorStatus")):
        value = _code(entry.get("value"))
        if value and value not in ("CLOSED", "NOT_AJAR", "INVALID", "UNKNOWN"):
            door = _tag(entry, "vehicleDoor", "door") or "door"
            if door != "ALL_DOORS":
                opened.append(_friendly(door))
    return opened


def _tires(metrics: dict[str, Any]) -> dict[str, Any] | None:
    entries = _entries(metrics.get("tirePressure"))
    if not entries:
        return None
    tires: dict[str, float] = {}
    for entry in entries:
        wheel = _tag(entry, "vehicleWheel", "wheel")
        kpa = _number(entry.get("value"))
        if wheel in WHEELS and kpa is not None and kpa > 0:
            tires[wheel.lower()] = round(kpa * KPA_TO_PSI, 1)
    if not tires:
        return None
    placard = _number(_value(metrics, "tirePressurePlacardFront"))
    result: dict[str, Any] = {"psi": tires, "updated": _updated(entries[0])}
    status = _code(_value(metrics, "tirePressureSystemStatus", "tirePressureStatus"))
    if status:
        result["system_status"] = status
    if placard:
        result["placard_psi"] = round(placard * KPA_TO_PSI, 1)
    return result


def _position(metrics: dict[str, Any]) -> dict[str, Any] | None:
    entry = _first(metrics, "position")
    if not entry:
        return None
    value = entry.get("value") if isinstance(entry.get("value"), dict) else {}
    location = value.get("location") if isinstance(value.get("location"), dict) else value
    lat = _number(location.get("lat", location.get("latitude")))
    lon = _number(location.get("lon", location.get("longitude")))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return {"lat": round(lat, 5), "lon": round(lon, 5), "updated": _updated(entry)}


def normalize_telemetry(payload: Any) -> dict[str, Any]:
    """Map a /telemetry answer to the fields the Lightning page shows.

    Unknown or missing metrics come back as ``None`` so the page can say
    "not reported" instead of failing.
    """
    if not isinstance(payload, dict):
        raise FordApiError("Ford's telemetry answer was not an object")
    metrics = payload.get("metrics") if isinstance(payload.get("metrics"), dict) else {}

    soc_entry = _first(metrics, "xevBatteryStateOfCharge", "xevBatteryActualStateOfCharge")
    soc = _number(soc_entry.get("value")) if soc_entry else None
    range_km = _number(_value(metrics, "xevBatteryRange"))
    charge_code = _code(_value(metrics, "xevBatteryChargeDisplayStatus"))
    plug_code = _code(_value(metrics, "xevPlugChargerStatus"))
    voltage = _number(_value(metrics, "xevBatteryChargerVoltageOutput"))
    current = _number(_value(metrics, "xevBatteryChargerCurrentOutput"))
    power_kw = None
    if voltage is not None and current is not None and voltage > 0 and current > 0:
        power_kw = voltage * current / 1000.0
    minutes_to_full = _number(_value(metrics, "xevBatteryTimeToFullCharge"))
    energy_kwh = _number(_value(metrics, "xevBatteryChargerEnergyOutput"))
    odometer_km = _number(_value(metrics, "odometer"))
    outside_c = _number(_value(metrics, "outsideTemperature"))
    low_voltage = _number(_value(metrics, "batteryVoltage"))

    plugged = None
    if plug_code:
        plugged = plug_code in ("CONNECTED", "PLUGGED_IN", "CHARGING")
    charging = charge_code in CHARGING_ACTIVE

    vin = payload.get("vin") if isinstance(payload.get("vin"), str) else ""
    return {
        "updated": payload.get("updateTime") if isinstance(payload.get("updateTime"), str) else _updated(soc_entry),
        "vin_suffix": vin[-4:] if len(vin) >= 4 else None,
        "battery": {
            "percent": _round(soc),
            "range_mi": _round(range_km * KM_TO_MI if range_km is not None else None),
            "range_km": _round(range_km),
            "updated": _updated(soc_entry),
        },
        "charging": {
            "status": charge_code or None,
            "label": CHARGE_LABELS.get(charge_code, _friendly(charge_code) or "Not reported"),
            "active": charging,
            "fault": charge_code in CHARGING_FAULT,
            "plugged_in": plugged,
            "plug_label": "Plugged in" if plugged else ("Unplugged" if plugged is False else "Not reported"),
            "power_kw": _round(power_kw, 1) if charging else None,
            "minutes_to_full": _round(minutes_to_full) if charging and minutes_to_full and minutes_to_full > 0 else None,
            "energy_added_kwh": _round(energy_kwh, 1) if energy_kwh is not None and energy_kwh > 0 else None,
            "power_type": _friendly(_code(_value(metrics, "xevChargeStationPowerType"))) or None,
        },
        "location": _position(metrics),
        "locks": _lock_state(metrics),
        "open_doors": _open_doors(metrics),
        "tires": _tires(metrics),
        "odometer_mi": _round(odometer_km * KM_TO_MI if odometer_km is not None else None),
        "ignition": _friendly(_code(_value(metrics, "ignitionStatus"))) or None,
        "outside_temp_f": _round(outside_c * 9 / 5 + 32 if outside_c is not None else None),
        "low_voltage_battery_v": _round(low_voltage, 1),
        "metric_names": sorted(name for name in metrics if isinstance(name, str))[:200],
    }


def vehicle_from_garage(payload: Any) -> dict[str, Any] | None:
    """Pick the truck from /garage, preferring an electric F-150."""
    vehicles: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        for key in ("vehicles", "garage", "data"):
            if isinstance(payload.get(key), list):
                vehicles = [item for item in payload[key] if isinstance(item, dict)]
                break
        else:
            vehicles = [payload] if payload.get("vin") or payload.get("vehicleId") else []
    elif isinstance(payload, list):
        vehicles = [item for item in payload if isinstance(item, dict)]
    if not vehicles:
        return None

    def score(item: dict[str, Any]) -> int:
        model = str(item.get("modelName", "")).lower()
        engine = str(item.get("engineType", "")).upper()
        return ("lightning" in model) * 2 + (engine in ("BEV", "EV", "ELECTRIC"))

    best = max(vehicles, key=score)
    vin = best.get("vin") if isinstance(best.get("vin"), str) else ""

    def text(key: str) -> str | None:
        value = best.get(key)
        return " ".join(str(value).split())[:60] if isinstance(value, (str, int)) and str(value).strip() else None

    return {
        "name": text("nickName"),
        "make": text("make"),
        "model": text("modelName"),
        "year": text("modelYear"),
        "color": text("color"),
        "vin_suffix": vin[-4:] if len(vin) >= 4 else None,
    }


def headline(vehicle: dict[str, Any]) -> str:
    """One short line for the sidebar, e.g. ``78% · 231 mi · Charging``."""
    parts: list[str] = []
    battery = vehicle.get("battery") or {}
    if battery.get("percent") is not None:
        parts.append(f"{battery['percent']}%")
    if battery.get("range_mi") is not None:
        parts.append(f"{battery['range_mi']} mi")
    charging = vehicle.get("charging") or {}
    if charging.get("active") or charging.get("fault"):
        parts.append(charging["label"])
    elif charging.get("plugged_in"):
        parts.append("Plugged in")
    elif (vehicle.get("locks") or {}).get("state") == "unlocked":
        parts.append("Unlocked")
    return " · ".join(parts) or "No data yet"


# ---------------------------------------------------------------------------
# Background poller with a status snapshot for the page
# ---------------------------------------------------------------------------


def _iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds")


@dataclass
class LightningState:
    state: str = "not_configured"
    message: str = ""
    vehicle: dict[str, Any] | None = None
    info: dict[str, Any] | None = None
    fetched_at: float | None = None
    next_poll_at: float | None = None
    error: str | None = None
    failures: int = 0
    sample: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


MESSAGES = {
    "not_configured": "Add your Ford developer app's Client ID and Secret, then link the truck.",
    "not_linked": "Run the one-time Ford sign-in to link the truck.",
    "waiting": "Linked. Waiting for the first update from Ford.",
    "ok": "",
    "stale": "Ford didn't answer the last check. Showing the last data received.",
    "rate_limited": "Ford asked the dashboard to slow down. It will try again later.",
    "relink_needed": "Ford's sign-in expired or was revoked. Run the Ford sign-in again.",
    "error": "Couldn't read the truck's status.",
}


class LightningService:
    def __init__(self, data_dir: Path, transport: Transport | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.data_dir = data_dir
        self.transport = transport
        self.clock = clock
        self.state = LightningState(message=MESSAGES["not_configured"])
        self._client: FordClient | None = None
        self._lock = asyncio.Lock()

    def _set(self, state: str, message: str | None = None) -> None:
        self.state.state = state
        self.state.message = MESSAGES.get(state, "") if message is None else message

    def _reset(self, state: str) -> None:
        self.state = LightningState(state=state, message=MESSAGES[state],
                                    next_poll_at=self.state.next_poll_at)

    def _client_for(self, config: FordConfig) -> FordClient | None:
        """Treat the token file as authoritative, including its removal."""
        if not config.configured:
            self._client = None
            self._reset("not_configured")
            return None
        stored = load_tokens(self.data_dir)
        if stored is None:
            self._client = None
            self._reset("not_linked")
            return None
        if self._client is None or self._client.config != config or self._client.tokens != stored:
            self._client = FordClient(config, self.data_dir, self.transport, self.clock)
            self._reset("waiting")
        return self._client

    def _link_current(self, client: FordClient) -> bool:
        return (self._client is client and client.config == load_config(self.data_dir)
                and client.tokens is not None and client.tokens == load_tokens(self.data_dir))

    async def refresh(self) -> float:
        """Poll Ford once and return how many seconds to wait before the next poll."""
        async with self._lock:
            if self.state.sample:
                return poll_interval()
            config = load_config(self.data_dir)
            client = self._client_for(config)
            if client is None or client.tokens is None:
                return NOT_LINKED_RECHECK_SECONDS
            if self.state.state == "relink_needed" and self.state.extra.get("refresh_token") == client.tokens.refresh_token:
                return NOT_LINKED_RECHECK_SECONDS
            interval = poll_interval()
            try:
                info = self.state.info
                if info is None:
                    try:
                        info = vehicle_from_garage(await client.garage())
                    except FordApiError:
                        info = None  # the page still works without the model name
                vehicle = normalize_telemetry(await client.telemetry())
                if not self._link_current(client):
                    raise FordLinkChanged("Ford linkage changed during polling")
            except FordLinkChanged:
                self._client_for(load_config(self.data_dir))
                return NOT_LINKED_RECHECK_SECONDS
            except FordRateLimited as exc:
                self.state.failures += 1
                wait = exc.retry_after if exc.retry_after is not None else interval * (2 ** min(self.state.failures, 4))
                self._set("rate_limited")
                self.state.error = "rate_limited"
                return min(MAX_BACKOFF_SECONDS, max(interval, wait))
            except FordAuthError:
                if not self._link_current(client):
                    self._client_for(load_config(self.data_dir))
                    return NOT_LINKED_RECHECK_SECONDS
                self._reset("relink_needed")
                self.state.extra["refresh_token"] = client.tokens.refresh_token
                self.state.error = "authorization_failed"
                return NOT_LINKED_RECHECK_SECONDS
            except (FordApiError, OSError, asyncio.TimeoutError) as exc:
                self.state.failures += 1
                self.state.error = type(exc).__name__ if not isinstance(exc, FordApiError) else str(exc)[:200]
                self._set("stale" if self.state.vehicle else "error")
                return min(MAX_BACKOFF_SECONDS, interval * (2 ** min(self.state.failures, 4)))
            except Exception as exc:  # a network library error we don't know by name
                self.state.failures += 1
                self.state.error = type(exc).__name__
                self._set("stale" if self.state.vehicle else "error")
                return min(MAX_BACKOFF_SECONDS, interval * (2 ** min(self.state.failures, 4)))
            self.state.info = info
            self.state.vehicle = vehicle
            self.state.fetched_at = self.clock()
            self.state.failures = 0
            self.state.error = None
            self.state.extra.pop("refresh_token", None)
            self._set("ok")
            return interval

    async def run(self, initial_delay: float = 15.0) -> None:
        # A short pause keeps quick restarts (and test runs) from calling Ford at all.
        self.state.next_poll_at = self.clock() + initial_delay
        await asyncio.sleep(initial_delay)
        while True:
            try:
                wait = await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # keep polling even if a file or config read fails
                self.state.error = type(exc).__name__
                wait = poll_interval()
            self.state.next_poll_at = self.clock() + wait
            await asyncio.sleep(wait)

    def use_sample(self, vehicle: dict[str, Any], info: dict[str, Any]) -> None:
        """Show made-up data (screenshots and demos only)."""
        self.state = LightningState(state="ok", vehicle=vehicle, info=info, fetched_at=self.clock(), sample=True)

    def snapshot(self) -> dict[str, Any]:
        if not self.state.sample:
            self._client_for(load_config(self.data_dir))
        state = self.state
        vehicle = state.vehicle
        freshness = telemetry_freshness(vehicle, self.clock()) if vehicle else "unknown"
        effective_state = state.state
        message = state.message
        if state.sample:
            freshness = "sample"
        elif state.state == "ok" and (freshness != "fresh" or not state.fetched_at
                                      or self.clock() - state.fetched_at > telemetry_max_age()):
            effective_state = "stale"
            message = "Ford returned old or undated vehicle data. This is last known status, not live telemetry."
        if vehicle:
            line = headline(vehicle)
            if effective_state != "ok":
                line = "Last known · " + line
        else:
            line = {
                "not_configured": "Not set up",
                "not_linked": "Not linked",
                "waiting": "Waiting for Ford",
                "relink_needed": "Sign in again",
                "rate_limited": "Waiting for Ford",
            }.get(effective_state, "Offline")
        return {
            "state": effective_state,
            "message": message,
            "headline": line,
            "read_only": True,
            "sample": state.sample,
            "freshness": freshness,
            "info": state.info,
            "vehicle": vehicle,
            "fetched_at": _iso(state.fetched_at),
            "next_poll_at": _iso(state.next_poll_at),
            "error": state.error,
        }


def telemetry_max_age() -> float:
    return max(MIN_TELEMETRY_FRESH_SECONDS, 2 * poll_interval())


def telemetry_freshness(vehicle: dict[str, Any], now: float) -> str:
    """Source time, not successful HTTP retrieval, determines freshness."""
    timestamps = [vehicle.get("updated")]
    battery = vehicle.get("battery") or {}
    if battery.get("percent") is not None or battery.get("range_mi") is not None:
        timestamps.append(battery.get("updated"))
    ages = []
    for value in timestamps:
        if not isinstance(value, str):
            return "unknown"
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                return "unknown"
            age = now - timestamp.timestamp()
        except (ValueError, OverflowError, OSError):
            return "unknown"
        if not math.isfinite(age) or age < -MAX_CLOCK_SKEW_SECONDS:
            return "unknown"
        ages.append(age)
    return "stale" if max(ages) > telemetry_max_age() else "fresh"


SAMPLE_INFO = {"name": "Lightning", "make": "Ford", "model": "F-150 Lightning", "year": "2024",
               "color": None, "vin_suffix": "0000"}


def sample_telemetry() -> dict[str, Any]:
    """Made-up telemetry in Ford's shape, used for screenshots and tests."""
    t = "2026-12-13T12:40:00Z"
    return {
        "updateTime": t,
        "vin": "1FTVW1EL0000X0000",
        "metrics": {
            "xevBatteryStateOfCharge": {"updateTime": t, "value": 78.0},
            "xevBatteryRange": {"updateTime": t, "value": 372.0},
            "xevBatteryChargeDisplayStatus": {"updateTime": t, "value": "IN_PROGRESS"},
            "xevPlugChargerStatus": {"updateTime": t, "value": "CONNECTED"},
            "xevBatteryChargerVoltageOutput": {"updateTime": t, "value": 240.0},
            "xevBatteryChargerCurrentOutput": {"updateTime": t, "value": 40.0},
            "xevBatteryTimeToFullCharge": {"updateTime": t, "value": 155.0},
            "xevChargeStationPowerType": {"updateTime": t, "value": "AC_LEVEL_2"},
            "odometer": {"updateTime": t, "value": 30577.0},
            "ignitionStatus": {"updateTime": t, "value": "OFF"},
            "outsideTemperature": {"updateTime": t, "value": 4.0},
            "batteryVoltage": {"updateTime": t, "value": 12.6},
            "position": {"updateTime": t, "value": {"location": {"lat": 35.0, "lon": -80.0, "alt": 200.0}}},
            "doorLockStatus": [{"updateTime": t, "value": "LOCKED", "vehicleDoor": "ALL_DOORS"}],
            "doorStatus": [{"updateTime": t, "value": "CLOSED", "vehicleDoor": "DRIVER"}],
            "tirePressure": [
                {"updateTime": t, "value": 290.0, "vehicleWheel": "FRONT_LEFT"},
                {"updateTime": t, "value": 293.0, "vehicleWheel": "FRONT_RIGHT"},
                {"updateTime": t, "value": 296.0, "vehicleWheel": "REAR_LEFT"},
                {"updateTime": t, "value": 294.0, "vehicleWheel": "REAR_RIGHT"},
            ],
        },
    }
