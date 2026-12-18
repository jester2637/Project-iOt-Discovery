import asyncio
import json
import stat
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from iot_discovery import ford_lightning as fl
from iot_discovery.ford_lightning import (
    FordAuthError,
    FordClient,
    HttpResponse,
    LightningService,
    Tokens,
    authorize_url,
    code_from_redirect,
    headline,
    load_config,
    load_tokens,
    normalize_telemetry,
    sample_telemetry,
    save_tokens,
    vehicle_from_garage,
)

GARAGE = {"vehicles": [
    {"vin": "1FTVW1EL9NWG00001", "make": "Ford", "modelName": "F-150 Lightning", "modelYear": "2023",
     "nickName": "Bolt", "engineType": "BEV", "color": "Antimatter Blue"},
]}


class FakeFord:
    """Scripted stand-in for Ford's token and data endpoints."""

    def __init__(self, routes):
        self.routes = {key: list(value) for key, value in routes.items()}
        self.calls = []

    async def __call__(self, method, url, *, headers, data=None):
        self.calls.append((method, url, dict(headers), dict(data or {})))
        key = urlsplit(url).path.rsplit("/", 1)[-1]
        queue = self.routes[key]
        status, body, extra = queue.pop(0) if len(queue) > 1 else queue[0]
        return HttpResponse(status=status, headers=extra or {}, body=json.dumps(body).encode())


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def fresh_telemetry(now=1_000_000.0):
    # Keep source timestamps aligned with the deterministic test clock.
    stamp = datetime.fromtimestamp(now, tz=timezone.utc).isoformat()
    return json.loads(json.dumps(sample_telemetry()).replace("2026-12-13T12:40:00Z", stamp))


def ok(body, headers=None):
    return (200, body, headers)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("CREDENTIALS_DIRECTORY", "IOT_DISCOVERY_FORD_CLIENT_ID", "IOT_DISCOVERY_FORD_CLIENT_SECRET",
                 "IOT_DISCOVERY_FORD_REDIRECT_URI", "IOT_DISCOVERY_FORD_POLL_INTERVAL", "IOT_DISCOVERY_FORD_API_BASE",
                 "IOT_DISCOVERY_FORD_TOKEN_URL", "IOT_DISCOVERY_FORD_AUTH_URL"):
        monkeypatch.delenv(name, raising=False)


def linked(tmp_path, expires_at=2_000_000.0):
    fl.write_private_json(fl.ford_dir(tmp_path) / fl.CREDENTIALS_NAME,
                          {"client_id": "cid-123", "client_secret": "shh", "redirect_uri": "http://localhost/fordconnect"})
    save_tokens(tmp_path, Tokens("access-1", "refresh-1", expires_at))


# ---- configuration and secrets -------------------------------------------------

def test_unconfigured_by_default(tmp_path):
    config = load_config(tmp_path)
    assert not config.configured
    assert config.source == "none"
    assert config.api_base == "https://api.vehicle.ford.com/fcon-query/v1"


def test_environment_overrides_file(tmp_path, monkeypatch):
    linked(tmp_path)
    monkeypatch.setenv("IOT_DISCOVERY_FORD_CLIENT_ID", "env-id")
    config = load_config(tmp_path)
    assert config.client_id == "env-id"
    assert config.client_secret == "shh"
    assert config.source == "environment+file"


def test_systemd_credentials_win(tmp_path, monkeypatch):
    creds = tmp_path / "creds"
    creds.mkdir()
    (creds / "ford_client_id").write_text("sd-id\n")
    (creds / "ford_client_secret").write_text("sd-secret\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(creds))
    monkeypatch.setenv("IOT_DISCOVERY_FORD_CLIENT_ID", "env-id")
    config = load_config(tmp_path)
    assert (config.client_id, config.client_secret, config.source) == ("sd-id", "sd-secret", "systemd_credentials")


def test_secret_files_are_owner_only(tmp_path):
    linked(tmp_path)
    for name in (fl.CREDENTIALS_NAME, fl.TOKENS_NAME):
        mode = stat.S_IMODE((fl.ford_dir(tmp_path) / name).stat().st_mode)
        assert mode == 0o600
    assert not list(fl.ford_dir(tmp_path).glob("*.tmp"))


def test_poll_interval_has_a_floor(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_FORD_POLL_INTERVAL", "5")
    assert fl.poll_interval() == fl.MIN_POLL_SECONDS
    monkeypatch.setenv("IOT_DISCOVERY_FORD_POLL_INTERVAL", "nonsense")
    assert fl.poll_interval() == fl.DEFAULT_POLL_SECONDS


def test_broken_token_file_reads_as_not_linked(tmp_path):
    fl.ford_dir(tmp_path).mkdir(parents=True)
    (fl.ford_dir(tmp_path) / fl.TOKENS_NAME).write_text("{oops")
    assert load_tokens(tmp_path) is None


# ---- sign-in helpers -----------------------------------------------------------

def test_authorize_url_carries_client_and_state(tmp_path):
    linked(tmp_path)
    url = authorize_url(load_config(tmp_path), "state-xyz")
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == fl.DEFAULT_AUTH_URL
    query = parse_qs(parts.query)
    assert query["client_id"] == ["cid-123"]
    assert query["response_type"] == ["code"]
    assert query["redirect_uri"] == ["http://localhost/fordconnect"]
    assert query["state"] == ["state-xyz"]
    assert "openid" in query["scope"][0]


def test_code_from_redirect_checks_state():
    assert code_from_redirect("http://localhost/fordconnect?code=abc&state=s1", "s1") == "abc"
    with pytest.raises(FordAuthError):
        code_from_redirect("http://localhost/fordconnect?code=abc&state=other", "s1")
    with pytest.raises(FordAuthError):
        code_from_redirect("http://localhost/fordconnect?error=access_denied&state=s1", "s1")
    with pytest.raises(FordAuthError):
        code_from_redirect("http://localhost/fordconnect?state=s1", "s1")


def test_exchange_code_saves_tokens(tmp_path):
    linked(tmp_path)
    (fl.ford_dir(tmp_path) / fl.TOKENS_NAME).unlink()
    fake = FakeFord({"token": [ok({"access_token": "a", "refresh_token": "r", "expires_in": 1200})]})
    clock = Clock()
    client = FordClient(load_config(tmp_path), tmp_path, fake, clock)
    asyncio.run(client.exchange_code("the-code"))
    method, url, _headers, form = fake.calls[0]
    assert method == "POST"
    assert url == "https://api.vehicle.ford.com/dah2vb2cprod.onmicrosoft.com/oauth2/v2.0/token?p=B2C_1A_FCON_AUTHORIZE"
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == "the-code"
    assert form["redirect_uri"] == "http://localhost/fordconnect"
    stored = load_tokens(tmp_path)
    assert (stored.access_token, stored.refresh_token, stored.expires_at) == ("a", "r", clock.now + 1200)


# ---- data client ---------------------------------------------------------------

def test_client_only_reads(tmp_path):
    linked(tmp_path)
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [ok(fresh_telemetry())]})
    client = FordClient(load_config(tmp_path), tmp_path, fake, Clock())
    asyncio.run(client.garage())
    asyncio.run(client.telemetry())
    assert [(method, url) for method, url, *_ in fake.calls] == [
        ("GET", "https://api.vehicle.ford.com/fcon-query/v1/garage"),
        ("GET", "https://api.vehicle.ford.com/fcon-query/v1/telemetry"),
    ]
    assert fake.calls[0][2]["Authorization"] == "Bearer access-1"


def test_expired_access_token_is_refreshed_first(tmp_path):
    linked(tmp_path, expires_at=1_000_010.0)  # inside the early-refresh window
    fake = FakeFord({
        "token": [ok({"access_token": "access-2", "expires_in": 1200})],  # Ford may omit a new refresh token
        "telemetry": [ok(fresh_telemetry())],
    })
    client = FordClient(load_config(tmp_path), tmp_path, fake, Clock())
    asyncio.run(client.telemetry())
    assert fake.calls[0][1] == "https://api.vehicle.ford.com/dah2vb2cprod.onmicrosoft.com/oauth2/v2.0/token?p=B2C_1A_FCON_AUTHORIZE"
    assert fake.calls[0][3]["grant_type"] == "refresh_token"
    assert fake.calls[0][3]["refresh_token"] == "refresh-1"
    assert fake.calls[1][2]["Authorization"] == "Bearer access-2"
    assert load_tokens(tmp_path).refresh_token == "refresh-1"


def test_401_triggers_one_refresh_and_retry(tmp_path):
    linked(tmp_path)
    fake = FakeFord({
        "telemetry": [(401, {}, None), ok(fresh_telemetry())],
        "token": [ok({"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 1200})],
    })
    client = FordClient(load_config(tmp_path), tmp_path, fake, Clock())
    asyncio.run(client.telemetry())
    assert [call[0] for call in fake.calls] == ["GET", "POST", "GET"]
    assert load_tokens(tmp_path).refresh_token == "refresh-2"


def test_rejected_refresh_means_relink(tmp_path):
    linked(tmp_path, expires_at=0)
    fake = FakeFord({"token": [(400, {"error": "invalid_grant"}, None)]})
    client = FordClient(load_config(tmp_path), tmp_path, fake, Clock())
    with pytest.raises(FordAuthError):
        asyncio.run(client.telemetry())


# ---- telemetry normalisation ---------------------------------------------------

def test_sample_telemetry_maps_to_page_fields():
    vehicle = normalize_telemetry(sample_telemetry())
    assert vehicle["battery"] == {"percent": 78, "range_mi": 231, "range_km": 372, "updated": "2026-12-13T12:40:00Z"}
    charging = vehicle["charging"]
    assert charging["label"] == "Charging" and charging["active"] is True
    assert charging["plugged_in"] is True
    assert charging["power_kw"] == 9.6
    assert charging["minutes_to_full"] == 155
    assert vehicle["locks"]["state"] == "locked"
    assert vehicle["open_doors"] == []
    assert vehicle["tires"]["psi"] == {"front_left": 42.1, "front_right": 42.5, "rear_left": 42.9, "rear_right": 42.6}
    assert vehicle["location"] == {"lat": 35.0, "lon": -80.0, "updated": "2026-12-13T12:40:00Z"}
    assert vehicle["odometer_mi"] == 19000
    assert vehicle["outside_temp_f"] == 39
    assert vehicle["vin_suffix"] == "0000"
    assert "xevBatteryStateOfCharge" in vehicle["metric_names"]
    assert headline(vehicle) == "78% · 231 mi · Charging"


def test_missing_metrics_stay_empty_not_wrong():
    vehicle = normalize_telemetry({"updateTime": "2026-12-13T00:00:00Z", "metrics": {}})
    assert vehicle["battery"]["percent"] is None
    assert vehicle["charging"]["label"] == "Not reported"
    assert vehicle["charging"]["plugged_in"] is None
    assert vehicle["location"] is None
    assert vehicle["tires"] is None
    assert vehicle["locks"] == {"state": "unknown", "label": "Unknown"}
    assert headline(vehicle) == "No data yet"


def test_unlocked_doors_and_open_door_and_bad_values():
    t = "2026-12-13T00:00:00Z"
    vehicle = normalize_telemetry({"metrics": {
        "xevBatteryStateOfCharge": {"value": "not-a-number"},
        "xevPlugChargerStatus": {"value": "DISCONNECTED"},
        "xevBatteryChargeDisplayStatus": {"value": "NOT_READY"},
        "doorLockStatus": [{"value": "UNLOCKED", "vehicleDoor": "ALL_DOORS", "updateTime": t}],
        "doorStatus": [{"value": "AJAR", "tags": {"vehicleDoor": "TAILGATE"}}, {"value": "CLOSED", "vehicleDoor": "DRIVER"}],
        "position": {"value": {"location": {"lat": 0, "lon": 0}}},
        "tirePressure": [{"value": 250, "vehicleWheel": "SPARE"}],
    }})
    assert vehicle["battery"]["percent"] is None
    assert vehicle["charging"]["plug_label"] == "Unplugged"
    assert vehicle["charging"]["power_kw"] is None
    assert vehicle["locks"]["state"] == "unlocked"
    assert vehicle["open_doors"] == ["Tailgate"]
    assert vehicle["location"] is None
    assert vehicle["tires"] is None
    assert headline(vehicle) == "Unlocked"


def test_garage_prefers_the_lightning():
    payload = {"vehicles": [{"vin": "ABC1234", "modelName": "Bronco", "engineType": "ICE"}, *GARAGE["vehicles"]]}
    info = vehicle_from_garage(payload)
    assert info["model"] == "F-150 Lightning"
    assert info["vin_suffix"] == "0001"
    assert info["name"] == "Bolt"
    assert vehicle_from_garage({"vehicles": []}) is None


# ---- poller --------------------------------------------------------------------

def test_service_states_without_setup(tmp_path):
    service = LightningService(tmp_path, transport=FakeFord({}), clock=Clock())
    assert asyncio.run(service.refresh()) == fl.NOT_LINKED_RECHECK_SECONDS
    assert service.snapshot()["state"] == "not_configured"
    fl.write_private_json(fl.ford_dir(tmp_path) / fl.CREDENTIALS_NAME, {"client_id": "a", "client_secret": "b"})
    assert service.snapshot()["state"] == "not_linked"
    assert service.snapshot()["headline"] == "Not linked"


def test_service_happy_path_then_stale(tmp_path):
    linked(tmp_path)
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [ok(fresh_telemetry()), (503, {}, None)]})
    service = LightningService(tmp_path, transport=fake, clock=Clock())
    assert asyncio.run(service.refresh()) == fl.DEFAULT_POLL_SECONDS
    snap = service.snapshot()
    assert snap["state"] == "ok"
    assert snap["read_only"] is True
    assert snap["headline"] == "78% · 231 mi · Charging"
    assert snap["info"]["model"] == "F-150 Lightning"
    wait = asyncio.run(service.refresh())
    assert wait > fl.DEFAULT_POLL_SECONDS  # backs off after a failure
    snap = service.snapshot()
    assert snap["state"] == "stale"
    assert snap["vehicle"]["battery"]["percent"] == 78  # keeps the last good reading
    assert all(method == "GET" for method, *_ in fake.calls)


def test_service_honours_retry_after(tmp_path):
    linked(tmp_path)
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [(429, {}, {"retry-after": "900"})]})
    service = LightningService(tmp_path, transport=fake, clock=Clock())
    assert asyncio.run(service.refresh()) == 900
    assert service.snapshot()["state"] == "rate_limited"


def test_service_stops_calling_ford_until_relinked(tmp_path):
    linked(tmp_path, expires_at=0)
    fake = FakeFord({"token": [(400, {"error": "invalid_grant"}, None)]})
    service = LightningService(tmp_path, transport=fake, clock=Clock())
    asyncio.run(service.refresh())
    assert service.snapshot()["state"] == "relink_needed"
    calls = len(fake.calls)
    asyncio.run(service.refresh())
    assert len(fake.calls) == calls  # no hammering Ford with a dead sign-in
    save_tokens(tmp_path, Tokens("fresh", "refresh-new", 2_000_000.0))
    fake.routes = {"garage": [ok(GARAGE)], "telemetry": [ok(fresh_telemetry())]}
    asyncio.run(service.refresh())
    assert service.snapshot()["state"] == "ok"


def test_snapshot_never_exposes_tokens_or_full_vin(tmp_path):
    linked(tmp_path)
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [ok(fresh_telemetry())]})
    service = LightningService(tmp_path, transport=fake, clock=Clock())
    asyncio.run(service.refresh())
    text = json.dumps(service.snapshot())
    for secret in ("access-1", "refresh-1", "shh", "1FTVW1EL9NWG00001", "1FTVW1EL0000X0000"):
        assert secret not in text


def test_run_loop_polls_then_waits_and_cancels_cleanly(tmp_path):
    linked(tmp_path)
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [ok(fresh_telemetry())]})
    service = LightningService(tmp_path, transport=fake, clock=Clock())

    async def scenario():
        task = asyncio.create_task(service.run(initial_delay=0))
        for _ in range(20):
            await asyncio.sleep(0)
            if service.state.state == "ok":
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert service.snapshot()["state"] == "ok"
    assert len([call for call in fake.calls if call[1].endswith("/telemetry")]) == 1


def test_forget_clears_cache_and_stops_polling(tmp_path):
    linked(tmp_path)
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [ok(fresh_telemetry())]})
    service = LightningService(tmp_path, fake, Clock())
    asyncio.run(service.refresh())
    assert service.snapshot()["vehicle"] is not None
    fl.forget_tokens(tmp_path)
    snap = service.snapshot()
    assert snap["state"] == "not_linked"
    assert snap["vehicle"] is None and snap["info"] is None and snap["fetched_at"] is None
    calls = len(fake.calls)
    asyncio.run(service.refresh())
    assert len(fake.calls) == calls


def test_forget_during_token_refresh_cannot_restore_tokens(tmp_path):
    linked(tmp_path, expires_at=0)
    async def transport(method, url, **kwargs):
        assert method == "POST"
        fl.forget_tokens(tmp_path)
        return HttpResponse(200, {}, json.dumps({"access_token": "new", "refresh_token": "new", "expires_in": 1200}).encode())
    service = LightningService(tmp_path, transport, Clock())
    asyncio.run(service.refresh())
    assert load_tokens(tmp_path) is None
    assert service.snapshot()["state"] == "not_linked"
    assert service.snapshot()["vehicle"] is None


def test_forget_during_get_discards_response(tmp_path):
    linked(tmp_path)
    async def transport(method, url, **kwargs):
        fl.forget_tokens(tmp_path)
        return HttpResponse(200, {}, json.dumps(GARAGE).encode())
    service = LightningService(tmp_path, transport, Clock())
    asyncio.run(service.refresh())
    assert service.snapshot()["state"] == "not_linked"
    assert service.snapshot()["vehicle"] is None and service.snapshot()["info"] is None


def test_relink_during_refresh_does_not_overwrite_new_tokens(tmp_path):
    linked(tmp_path, expires_at=0)
    replacement = Tokens("fresh", "fresh-refresh", 2_000_000)
    async def transport(method, url, **kwargs):
        save_tokens(tmp_path, replacement)
        return HttpResponse(200, {}, json.dumps({"access_token": "old", "refresh_token": "old", "expires_in": 1200}).encode())
    service = LightningService(tmp_path, transport, Clock())
    asyncio.run(service.refresh())
    assert load_tokens(tmp_path) == replacement
    assert service.snapshot()["state"] == "waiting"


def test_successful_fetch_does_not_make_old_telemetry_live(tmp_path):
    linked(tmp_path)
    clock = Clock()
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [ok(fresh_telemetry(clock.now - 3600))]})
    service = LightningService(tmp_path, fake, clock)
    asyncio.run(service.refresh())
    snap = service.snapshot()
    assert snap["state"] == "stale" and snap["freshness"] == "stale"
    assert snap["headline"].startswith("Last known")
    assert snap["vehicle"]["battery"]["percent"] == 78


def test_snapshot_ages_out_without_another_poll(tmp_path):
    linked(tmp_path)
    clock = Clock()
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [ok(fresh_telemetry())]})
    service = LightningService(tmp_path, fake, clock)
    asyncio.run(service.refresh())
    assert service.snapshot()["freshness"] == "fresh"
    clock.now += 901
    assert service.snapshot()["state"] == "stale"


def test_unknown_source_timestamp_is_never_live(tmp_path):
    linked(tmp_path)
    fake = FakeFord({"garage": [ok(GARAGE)], "telemetry": [ok({"metrics": {}})]})
    service = LightningService(tmp_path, fake, Clock())
    asyncio.run(service.refresh())
    assert service.snapshot()["freshness"] == "unknown"
    assert service.snapshot()["state"] == "stale"
