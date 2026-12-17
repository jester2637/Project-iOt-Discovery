"""Opt-in, scoped MCP for vehicle energy/status. Never mount on the public MCP."""
from __future__ import annotations

import hmac
import os
import re
import stat
from pathlib import Path
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from starlette.responses import JSONResponse

from . import __version__

_TOKEN = re.compile(rb"[A-Za-z0-9_-]{32,128}")


def read_vehicle_token() -> bytes | None:
    """Read a distinct secret, never from the general control/admin token."""
    directory = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    explicit = os.environ.get("IOT_DISCOVERY_VEHICLE_MCP_TOKEN_FILE", "").strip()
    path = Path(directory) / "vehicle_mcp_token" if directory else None
    # An explicitly configured file is a fallback only if no systemd credential exists.
    if path is None or not path.exists():
        path = Path(explicit) if explicit else None
    if path is None:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
                return None
            if info.st_uid not in {0, os.getuid()}:
                return None
            data = f.read(257).strip()
        return data if _TOKEN.fullmatch(data) else None
    except (OSError, ValueError):
        return None


def vehicle_mcp_enabled() -> bool:
    return os.environ.get("IOT_DISCOVERY_VEHICLE_MCP_ENABLED", "0") == "1"


def energy_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Minimize and label cached telemetry; never return coordinates, locks, VIN or tokens."""
    vehicle = snapshot.get("vehicle") or {}
    battery = vehicle.get("battery") or {}
    charging = vehicle.get("charging") or {}
    current = (snapshot.get("state") == "ok" and snapshot.get("freshness") == "fresh"
               and not snapshot.get("sample") and battery.get("percent") is not None
               and battery.get("range_mi") is not None)
    return {
        "state": snapshot.get("state", "unavailable"),
        "freshness": snapshot.get("freshness", "unknown"),
        "sample": bool(snapshot.get("sample")),
        "current_energy_data": current,
        "read_only": True,
        "source_updated_at": vehicle.get("updated"),
        "battery_updated_at": battery.get("updated"),
        "fetched_at": snapshot.get("fetched_at"),
        "battery_percent": battery.get("percent"),
        "estimated_range_mi": battery.get("range_mi"),
        "charging_status": charging.get("label"),
        "plugged_in": charging.get("plugged_in"),
        "charging_power_kw": charging.get("power_kw"),
        "minutes_to_full": charging.get("minutes_to_full"),
        "guidance": ("Ford-reported energy estimate; not a guarantee of driving range."
                     if current else "Last-known, unavailable or sample data; do not treat as current."),
    }


def create_vehicle_mcp_server(snapshot: Callable[[], dict[str, Any]]) -> MCPServer:
    server = MCPServer(
        name="project-iot-vehicle-status",
        title="Project iOt Vehicle Status",
        version=__version__,
        instructions="Authenticated read-only cached vehicle energy status. Check freshness before use.",
    )

    @server.tool(description="Read Ford Lightning battery, estimated range and charging state from the cached appliance snapshot. Check current_energy_data and timestamps; no vehicle control or fresh Ford request.")
    async def get_lightning_energy_status() -> dict[str, Any]:
        return energy_snapshot(snapshot())

    return server


class VehicleMCPGateway:
    """Enforce auth before MCP initialization, listing, and every tool call."""

    def __init__(self, ready: Callable[[], bool]) -> None:
        self.app: Any | None = None
        self.ready = ready

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            if scope.get("type") == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return

        async def reject(code: int) -> None:
            headers = {"Cache-Control": "no-store, private", "Vary": "Authorization"}
            if code == 401:
                headers["WWW-Authenticate"] = "Bearer"
            await JSONResponse({"error": "Vehicle MCP unavailable or unauthorized"}, status_code=code,
                               headers=headers)(scope, receive, send)

        if not vehicle_mcp_enabled() or not self.ready() or self.app is None:
            await reject(503)
            return
        client = scope.get("client")
        if scope.get("scheme") != "https" and (not client or client[0] not in {"127.0.0.1", "::1"}):
            await reject(403)
            return
        expected = read_vehicle_token()
        if expected is None:
            await reject(503)
            return
        auth = [value for name, value in scope.get("headers", []) if name.lower() == b"authorization"]
        if len(auth) != 1 or not auth[0].startswith(b"Bearer ") or not hmac.compare_digest(auth[0][7:], expected):
            await reject(401)
            return

        async def private_send(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                message = dict(message)
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() not in {b"cache-control", b"vary"}]
                message["headers"] = headers + [(b"cache-control", b"no-store, private"), (b"vary", b"Authorization")]
            await send(message)

        await self.app(scope, receive, private_send)
