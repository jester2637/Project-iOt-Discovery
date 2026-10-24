from fastapi.testclient import TestClient

from iot_discovery.app import app


client = TestClient(app)


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert set(payload["discovery_sources"]) == {"neighbor", "mdns", "ssdp", "ble", "kasa"}


def test_rejects_unknown_discovery_source():
    response = client.post("/discover", json={"sources": ["bogus"]})
    assert response.status_code == 400


def test_categories_endpoint_returns_summary():
    response = client.get("/categories")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"counts", "classified", "unknown", "total"}
    assert payload["total"] == payload["classified"] + payload["unknown"]


def test_identity_candidates_endpoint_returns_reviewable_links():
    response = client.get("/identity-candidates")
    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload, list)
    if payload:
        assert {"left_device_id", "right_device_id", "confidence", "evidence"} <= set(payload[0])


def test_discovery_source_registry_snapshot_is_immutable():
    from iot_discovery import app as app_module
    assert isinstance(app_module.DISCOVERY_SOURCES, frozenset)


def test_discovery_source_catalog_is_non_mutating():
    response = client.get("/discovery-sources")
    assert response.status_code == 200
    payload = response.json()
    assert {item["source_id"] for item in payload} == {"ble", "kasa", "mdns", "neighbor", "ssdp"}
    assert all(item["mutating"] is False for item in payload)


def test_command_planner_catalog_is_non_mutating():
    response = client.get("/command-planners")
    assert response.status_code == 200
    payload = response.json()
    assert {item["adapter_id"] for item in payload} == {"kasa-local", "upnp-av"}
    assert all(item["mutating"] is False for item in payload)


def test_registry_integrity_endpoint_is_clean():
    response = client.get("/registry-integrity")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["issues"] == []


def test_device_identity_integrity_endpoint_is_read_only_report():
    response = client.get("/device-identity-integrity")
    assert response.status_code == 200
    payload = response.json()
    assert {"ok", "device_count", "error_count", "warning_count", "summary", "issues"} <= set(payload)
    assert set(payload["summary"]) == {
        "weak_mdns_only_devices",
        "duplicate_mdns_service_tuples",
        "foreign_eui64_addresses",
    }


def test_adapter_catalog_is_read_only_planned():
    response = client.get("/adapters")
    assert response.status_code == 200
    adapters = response.json()
    assert adapters
    assert all(item["status"] == "planned" for item in adapters)
    rows = {item["id"]: item for item in adapters}
    assert rows["kasa-local"]["probe_implemented"] is True
    assert rows["kasa-local"]["state_reader_implemented"] is True
    assert rows["kasa-local"]["control_executor_implemented"] is True
    assert rows["kasa-local"]["control_executor_enabled"] is False


def test_unknown_device_capability_contract_is_404():
    response = client.get("/devices/not-a-real-device/capability-contract")
    assert response.status_code == 404


def test_unknown_device_adapter_probe_is_404():
    response = client.post("/devices/not-a-real-device/probe-adapters")
    assert response.status_code == 404


def test_control_policy_endpoint_is_readable():
    response = client.get("/control-policy")
    assert response.status_code == 200
    payload = response.json()
    assert payload["enabled"] is False
    assert "reason" in payload


def test_control_executor_catalog_exposes_gated_kasa_writer():
    response = client.get("/control-executors")
    assert response.status_code == 200
    rows = {item["adapter_id"]: item for item in response.json()}
    assert rows["kasa-local"]["implemented"] is True
    assert rows["kasa-local"]["enabled"] is False
    assert rows["kasa-local"]["enable_env"] == "IOT_DISCOVERY_KASA_WRITE_ENABLED"
    assert rows["upnp-av"]["enabled"] is True


def test_state_provider_catalog_is_read_only():
    response = client.get("/state-providers")
    assert response.status_code == 200
    payload = response.json()
    assert {item["provider_id"] for item in payload} == {"kasa-local", "lg-webos-ssap", "samsung-tv-websocket", "upnp-av"}
    assert all(item["read_only"] is True for item in payload)


def test_lg_webos_credential_status_is_read_only_and_secret_free():
    response = client.get("/lg-webos-credential-status")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "configured", "client_key_configured", "certificate_pin_configured", "source",
        "per_device_configured_count", "per_device_device_ids",
    }
    assert isinstance(payload["per_device_configured_count"], int)
    assert isinstance(payload["per_device_device_ids"], list)
    assert "client_key" not in payload
    assert "certificate" not in payload


def test_openapi_exposes_generic_read_only_provider_state_route():
    schema = client.get("/openapi.json").json()
    path = "/devices/{device_id}/providers/{provider_id}/state"
    assert path in schema["paths"]
    assert set(schema["paths"][path]) == {"get"}


def test_unknown_device_command_plan_is_404():
    response = client.post(
        "/devices/not-a-real-device/command-plan",
        json={"operation": "media.pause", "parameters": {}},
    )
    assert response.status_code == 404


def test_security_policy_does_not_expose_tokens():
    response = client.get("/security-policy")
    assert response.status_code == 200
    payload = response.json()
    assert "admin_token_configured" in payload
    assert "control_token_configured" in payload
    assert all("token" not in str(value).lower() for value in payload.values())


def test_registry_clear_is_disabled_without_admin_token(monkeypatch):
    monkeypatch.delenv("IOT_DISCOVERY_ADMIN_TOKEN", raising=False)
    response = client.delete("/devices")
    assert response.status_code == 403


def test_security_policy_advertises_scoped_control_boundary():
    response = client.get("/security-policy")
    assert response.status_code == 200
    payload = response.json()
    assert payload["control_grant_issuance_requires_bearer"] is True
    assert payload["control_execution_requires_single_use_grant"] is True
    assert 5 <= payload["control_grant_ttl_seconds"] <= 300
    assert payload["control_requires_explicit_device_scope"] is True
    assert payload["control_requires_explicit_adapter_scope"] is True
    assert payload["control_requires_explicit_operation_scope"] is True
    assert payload["mcp_mutating_control_exposed"] is False


def test_execute_route_exists_but_is_not_mcp_exposed():
    schema = client.get("/openapi.json").json()
    assert "/devices/{device_id}/control-grant" in schema["paths"]
    assert "/devices/{device_id}/execute" in schema["paths"]
    assert "/control-audit" in schema["paths"]
    grant_params = schema["paths"]["/devices/{device_id}/control-grant"]["post"]["parameters"]
    execute_params = schema["paths"]["/devices/{device_id}/execute"]["post"]["parameters"]
    assert "authorization" in {item["name"] for item in grant_params}
    assert "X-Control-Grant" in {item["name"] for item in execute_params}
    assert "authorization" not in {item["name"] for item in execute_params}


def test_device_override_route_is_admin_protected():
    response = client.put(
        "/devices/not-a-real-device/override",
        json={"name": "Anything"},
    )
    assert response.status_code == 403


def test_openapi_exposes_protected_override_route():
    schema = client.get("/openapi.json").json()
    assert "/devices/{device_id}/override" in schema["paths"]
    assert "put" in schema["paths"]["/devices/{device_id}/override"]


def test_kasa_credential_status_does_not_expose_values(monkeypatch):
    monkeypatch.setenv("IOT_DISCOVERY_KASA_USERNAME", "user@example.com")
    monkeypatch.setenv("IOT_DISCOVERY_KASA_PASSWORD", "secret-value")
    response = client.get("/kasa-credential-status")
    assert response.status_code == 200
    payload = response.json()
    assert payload["configured"] is True
    assert payload["username_configured"] is True
    assert payload["password_configured"] is True
    assert "user@example.com" not in response.text
    assert "secret-value" not in response.text


def test_unknown_kasa_state_device_is_404():
    response = client.get("/devices/not-a-real-device/kasa-state")
    assert response.status_code == 404


def test_openapi_exposes_read_only_control_readiness_route():
    schema = client.get("/openapi.json").json()
    path = "/devices/{device_id}/control-readiness"
    assert path in schema["paths"]
    assert "post" in schema["paths"][path]


def test_safe_control_profile_catalog_is_read_only():
    response = client.get("/control-session-profiles")
    assert response.status_code == 200
    rows = {item["profile_id"]: item for item in response.json()}
    assert "office-power-roundtrip" in rows
    assert rows["office-power-roundtrip"]["operation"] == "power.set"
    assert rows["office-power-roundtrip"]["target_parameters"] == {"on": False}
    assert "laundry-brightness-roundtrip" in rows
    assert rows["laundry-brightness-roundtrip"]["operation"] == "light.set_brightness"
    assert rows["laundry-brightness-roundtrip"]["target_parameters"] == {"brightness": 50}
    assert rows["laundry-brightness-roundtrip"]["required_state"] == {"power.on": False}


def test_openapi_exposes_only_read_only_safe_control_planning_surface():
    schema = client.get("/openapi.json").json()
    assert set(schema["paths"]["/control-session-profiles"]) == {"get"}
    plan_path = "/control-session-profiles/{profile_id}/plan"
    assert set(schema["paths"][plan_path]) == {"post"}
    assert "/control-session-profiles/{profile_id}/arm" not in schema["paths"]
    assert "/control-session-profiles/{profile_id}/execute" not in schema["paths"]


def test_safe_control_plan_captures_fresh_recovery_baseline(monkeypatch):
    import asyncio
    from iot_discovery import app as app_module
    from iot_discovery.control_sessions import safe_control_profile
    from iot_discovery.live_state import LiveStateStore
    from iot_discovery.models import DeviceRecord

    profile = safe_control_profile("office-power-roundtrip")
    device = DeviceRecord(
        id=profile.device_id, names={"Office"},
        ip_addresses={profile.expected_ip}, mac_addresses={profile.expected_mac},
        capabilities={"kasa.local", "power.switch"}, model="HS200",
        device_type="smart_switch", category="smart_home",
    )
    store = LiveStateStore()
    asyncio.run(store.update(device.id, "kasa-local", {"power.on": True}, stale_after_seconds=300))
    live = asyncio.run(store.get(device.id))

    async def fake_list_devices():
        return [device]

    async def fake_live_state(device_id: str):
        assert device_id == device.id
        return live

    monkeypatch.setattr(app_module.registry, "list_devices", fake_list_devices)
    monkeypatch.setattr(app_module.live_state, "get", fake_live_state)
    response = client.post(f"/control-session-profiles/{profile.profile_id}/plan")
    assert response.status_code == 200
    payload = response.json()
    assert payload["session_plannable"] is True
    assert payload["session"]["baseline_parameters"] == {"on": True}
    assert payload["session"]["target_parameters"] == {"on": False}
    assert payload["readiness"]["global_control_enabled"] is False
