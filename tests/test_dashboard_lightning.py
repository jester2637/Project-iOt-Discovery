import json
import re
import time

import pytest
from pathlib import Path

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.ford_lightning import SAMPLE_INFO, LightningService, normalize_telemetry, sample_telemetry
from iot_discovery.operator_sessions import OperatorSessionManager, token_digest

STATIC = Path(__file__).resolve().parents[1] / "src" / "iot_discovery" / "static"
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "FORD_LIGHTNING_ENABLED", True)
    monkeypatch.setattr(app_module, "FORD_LIGHTNING_SAMPLE", False)
    monkeypatch.setattr(app_module, "operator_sessions", OperatorSessionManager())
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSIONS_ENABLED", "1")
    ticket = tmp_path / "pair.json"
    token = "482691"
    ticket.write_text(json.dumps({"token_digest": token_digest(token), "expires_at": time.time() + 120}))
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_PAIRING_FILE", str(ticket))
    monkeypatch.setenv("IOT_DISCOVERY_OPERATOR_SESSION_STORE", str(tmp_path / "sessions.json"))
    client = TestClient(app_module.app, base_url="https://testserver")
    assert client.post("/operator/pair", json={"token": token}).status_code == 200
    return client


def test_lightning_endpoint_reports_setup_needed(tmp_path, monkeypatch, client):
    monkeypatch.delenv("IOT_DISCOVERY_FORD_CLIENT_ID", raising=False)
    monkeypatch.delenv("IOT_DISCOVERY_FORD_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    monkeypatch.setattr(app_module, "lightning", LightningService(tmp_path))
    response = client.get("/api/vehicles/lightning")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    payload = response.json()
    assert payload["state"] == "not_configured"
    assert payload["headline"] == "Not set up"
    assert payload["read_only"] is True
    assert payload["vehicle"] is None


def test_lightning_endpoint_serves_sample(tmp_path, monkeypatch, client):
    service = LightningService(tmp_path)
    service.use_sample(normalize_telemetry(sample_telemetry()), dict(SAMPLE_INFO))
    monkeypatch.setattr(app_module, "lightning", service)
    payload = client.get("/api/vehicles/lightning").json()
    assert payload["state"] == "ok"
    assert payload["sample"] is True
    assert payload["headline"] == "78% · 231 mi · Charging"
    assert payload["vehicle"]["tires"]["psi"]["front_left"] == 42.1


def test_unpaired_and_invalid_operator_cannot_get_vehicle_data(tmp_path, monkeypatch, client):
    service = LightningService(tmp_path)
    service.use_sample(normalize_telemetry(sample_telemetry()), dict(SAMPLE_INFO))
    monkeypatch.setattr(app_module, "lightning", service)
    # Even when the in-memory snapshot contains data, only explicit sample mode is public.
    anon = TestClient(app_module.app, base_url="https://testserver")
    for cookies in ({}, {"iot_operator_session": "invalid"}):
        response = anon.get("/api/vehicles/lightning", cookies=cookies)
        assert response.status_code == 403
        assert "no-store" in response.headers["cache-control"]
        assert "vehicle" not in response.json()
        assert "35.0" not in response.text
    assert client.get("/api/vehicles/lightning").status_code == 200
    app_module.operator_sessions.clear()
    assert client.get("/api/vehicles/lightning").status_code == 403


def test_explicit_sample_mode_is_public_but_not_real_mode(tmp_path, monkeypatch, client):
    service = LightningService(tmp_path)
    service.use_sample(normalize_telemetry(sample_telemetry()), dict(SAMPLE_INFO))
    monkeypatch.setattr(app_module, "lightning", service)
    monkeypatch.setattr(app_module, "FORD_LIGHTNING_SAMPLE", True)
    anon = TestClient(app_module.app, base_url="https://testserver")
    assert anon.get("/api/vehicles/lightning").json()["sample"] is True
    monkeypatch.setattr(app_module, "lightning", LightningService(tmp_path))
    assert anon.get("/api/vehicles/lightning").status_code == 403


def test_disabled_integration_does_not_serve_status(tmp_path, monkeypatch, client):
    monkeypatch.setattr(app_module, "FORD_LIGHTNING_ENABLED", False)
    response = client.get("/api/vehicles/lightning")
    assert response.status_code == 503
    assert "no-store" in response.headers["cache-control"]


def test_lightning_has_no_write_routes():
    routes = [route for route in app_module.app.routes if "lightning" in getattr(route, "path", "")]
    assert routes
    assert all(getattr(route, "methods", set()) <= {"GET", "HEAD"} for route in routes)


def test_dashboard_has_lightning_page_in_sidebar():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'id="tabLightning"' in html and 'data-view="lightning"' in html
    assert 'id="navLightningStatus"' in html
    assert 'id="lightningView"' in html and 'aria-labelledby="tabLightning"' in html
    assert '/static/lightning.js' in html
    assert html.index("/static/lightning.js") < html.index("/static/shell.js")
    shell = (STATIC / "shell.js").read_text(encoding="utf-8")
    assert 'lightning: "lightningView"' in shell


def test_lightning_script_only_reads_from_the_appliance():
    script = (STATIC / "lightning.js").read_text(encoding="utf-8")
    assert '"/api/vehicles/lightning"' in script
    assert "method:" not in script  # every fetch is a plain GET
    # The browser never talks to Ford directly: every fetch targets this app's own API.
    fetch_targets = re.findall(r"fetch\(\s*([^,)]+)", script)
    assert fetch_targets == ['"/api/vehicles/lightning"']
    assert "api.vehicle.ford.com" not in script
    assert "innerHTML" in script and "esc(" in script
