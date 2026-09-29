import asyncio
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.control_sessions import safe_control_profile
from iot_discovery.dynamic_executable_profiles import (
    build_dynamic_executable_profile_record,
    build_dynamic_executable_profile_registry_view,
)
from iot_discovery.dynamic_profile_readiness import assess_dynamic_executable_profile_readiness
from iot_discovery.executable_profile_registration import build_executable_profile_registration_contracts
from iot_discovery.live_state import DeviceLiveState, LiveStateField
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.operator_sessions import OperatorSessionStatus
from iot_discovery.persistence import SCHEMA_VERSION, SQLiteStore
from iot_discovery.promotion_proposals import ExecutableProfilePromotionProposal
from iot_discovery.promotion_record_readiness import InertPromotionRecordReadiness, InertPromotionRecordReadinessSet
from iot_discovery.promotion_records import build_inert_promotion_record
from iot_discovery.runtime_baseline_binding import bind_executable_profile_runtime_baselines


def promotion_record():
    proposal = ExecutableProfilePromotionProposal(
        promotion_proposal_id="promotion-dynamic-test",
        inactive_profile_id="inactive-dynamic-test",
        proposal_id="reviewed-dynamic-test",
        activation_decision_id=71,
        activation_evidence_fingerprint="e" * 64,
        device_id="switch-dynamic-test",
        device_name="Dynamic Switch",
        adapter_id="kasa-local",
        operation="power.set",
        protocol="kasa",
        state_provider_id="kasa-local",
        expected_ip="192.168.99.92",
        expected_mac="aa:bb:cc:dd:ee:92",
        expected_model="HS200",
        required_capabilities=["kasa.local", "power.switch"],
        required_state_keys=["power.on"],
        target_parameters={"on": False},
        recovery_shape=[{"operation": "power.set", "parameter_keys": ["on"]}],
    )
    return build_inert_promotion_record(
        proposal, recorded_at="2026-09-28T19:45:00+00:00"
    ).model_dump(mode="json")


def promotion_readiness():
    r = promotion_record()
    item = InertPromotionRecordReadiness(
        record_id=r["record_id"], promotion_proposal_id=r["promotion_proposal_id"],
        inactive_profile_id=r["inactive_profile_id"], device_id=r["device_id"],
        device_name=r["device_name"], adapter_id=r["adapter_id"], operation=r["operation"],
        current=True, structural_match=True, blockers=[],
    )
    return InertPromotionRecordReadinessSet(
        record_count=1, current_count=1, blocked_count=0, records=[item]
    )


def live_snapshot(value=True):
    observed = datetime(2026, 9, 28, 19, 45, tzinfo=timezone.utc)
    return DeviceLiveState(
        device_id="switch-dynamic-test", available=True, updated_at=observed,
        fields={
            "power.on": LiveStateField(
                value=value, source="kasa-local", observed_at=observed,
                stale_after_seconds=300, age_seconds=5, fresh=True,
            )
        },
        fresh_fields=1, stale_fields=0,
    )


def registration_context():
    r = promotion_record()
    preliminary = build_executable_profile_registration_contracts(
        [r], promotion_readiness(),
        explicit_operator_authorization_supported=True,
        dynamic_registry_available=True,
    )
    bindings = bind_executable_profile_runtime_baselines(
        preliminary, {"switch-dynamic-test": live_snapshot(True)}
    )
    binding = bindings.bindings[0]
    status = {
        binding.promotion_record_id: (
            binding.binding_ready, "Fresh normalized runtime baseline is bound transiently."
        )
    }
    contracts = build_executable_profile_registration_contracts(
        [r], promotion_readiness(), baseline_status=status,
        explicit_operator_authorization_supported=True,
        dynamic_registry_available=True,
    )
    return contracts, bindings


def authenticated_operator(*args, **kwargs):
    return OperatorSessionStatus(
        authenticated=True, expires_at="2099-01-01T00:00:00Z",
        csrf_required=True, reason="ok",
    )


def test_dynamic_profile_is_real_safe_control_profile_but_not_execution_lookup_linked():
    contracts, bindings = registration_context()
    contract = contracts.contracts[0]
    binding = bindings.bindings[0]
    assert contract.registration_supported is True
    assert contract.executable_registry_mutation_supported is True
    items = {item.key: item for item in contract.prerequisites}
    assert items["registration.dynamic_registry"].satisfied is True
    assert items["registration.runtime_baseline_binding"].satisfied is True
    assert items["registration.explicit_operator_authorization"].implemented is True
    assert items["registration.explicit_operator_authorization"].satisfied is False

    record = build_dynamic_executable_profile_record(
        contract, binding, registered_at="2026-09-28T19:46:00+00:00"
    )
    assert record.profile_id.startswith("dynamic-")
    assert record.profile.required_state == {"power.on": True}
    assert record.profile.target_parameters == {"on": False}
    assert record.dynamic_registry_linked is True
    assert record.execution_lookup_linked is False
    assert record.armable is False
    assert record.control_authority_granted is False
    with pytest.raises(KeyError):
        safe_control_profile(record.profile_id)


def test_schema_v11_persists_dynamic_profile_append_only(tmp_path):
    contracts, bindings = registration_context()
    record = build_dynamic_executable_profile_record(
        contracts.contracts[0], bindings.bindings[0],
        registered_at="2026-09-28T19:46:00+00:00",
    ).model_dump(mode="json")
    store = SQLiteStore(tmp_path / "iot.db")
    store.save_dynamic_executable_profile(record)
    assert store.dynamic_executable_profiles() == [record]
    with pytest.raises(sqlite3.IntegrityError):
        store.save_dynamic_executable_profile(record)
    with sqlite3.connect(store.path) as connection:
        version = int(connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0])
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
    assert version == SCHEMA_VERSION == 12
    assert "dynamic_executable_profiles" in tables


def test_registry_view_keeps_every_dynamic_profile_non_armable():
    contracts, bindings = registration_context()
    record = build_dynamic_executable_profile_record(
        contracts.contracts[0], bindings.bindings[0],
        registered_at="2026-09-28T19:46:00+00:00",
    ).model_dump(mode="json")
    view = build_dynamic_executable_profile_registry_view([record])
    assert view.count == 1
    assert view.dynamic_registry_present is True
    assert view.execution_lookup_linked is False
    assert view.physical_control_enabled is False
    assert view.armable_count == 0
    assert view.profiles[0].armable is False


def test_operator_registration_records_profile_but_cannot_plan_or_execute_it(monkeypatch):
    contracts, bindings = registration_context()
    rows = []

    async def context():
        return contracts, bindings

    monkeypatch.setattr(app_module, "_current_executable_registration_context", context)
    monkeypatch.setattr(
        app_module.STORE, "dynamic_executable_profiles",
        lambda *, limit=1000: list(rows)[:limit],
    )
    monkeypatch.setattr(
        app_module.STORE, "save_dynamic_executable_profile",
        lambda record: rows.append(record),
    )
    monkeypatch.setattr(app_module.operator_sessions, "verify", authenticated_operator)

    with TestClient(app, base_url="https://iot.test") as client:
        client.cookies.set("iot_operator_session", "operator-cookie")
        response = client.post(
            "/operator/dynamic-executable-profiles",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={"registration_contract_id": contracts.contracts[0].registration_contract_id},
        )
        listing = client.get("/dynamic-executable-profiles")
        duplicate = client.post(
            "/operator/dynamic-executable-profiles",
            headers={"X-IOT-Operator-CSRF": "csrf"},
            json={"registration_contract_id": contracts.contracts[0].registration_contract_id},
        )
        dynamic_id = response.json()["record"]["profile_id"]
        plan = client.post(f"/control-session-profiles/{dynamic_id}/plan")
        schema = client.get("/openapi.json").json()

    assert response.status_code == 200
    payload = response.json()
    assert payload["executable_profile_registered"] is True
    assert payload["dynamic_registry_linked"] is True
    assert payload["execution_lookup_linked"] is False
    assert payload["armable"] is False
    assert payload["control_authority_granted"] is False
    assert payload["physical_control_enabled"] is False
    assert listing.status_code == 200 and listing.json()["count"] == 1
    assert duplicate.status_code == 409
    assert plan.status_code == 404
    assert set(schema["paths"]["/dynamic-executable-profiles"]) == {"get"}
    assert set(schema["paths"]["/operator/dynamic-executable-profiles"]) == {"post"}
    for forbidden in (
        "/operator/dynamic-executable-profiles/{profile_id}/arm",
        "/operator/dynamic-executable-profiles/{profile_id}/activate",
        "/operator/dynamic-executable-profiles/{profile_id}/execute",
    ):
        assert forbidden not in schema["paths"]


def test_mcp_lists_dynamic_profiles_but_has_no_dynamic_registration_or_control_tool():
    contracts, bindings = registration_context()
    record = build_dynamic_executable_profile_record(
        contracts.contracts[0], bindings.bindings[0],
        registered_at="2026-09-28T19:46:00+00:00",
    ).model_dump(mode="json")

    async def discoverer(sources, timeout, trigger):
        return {}

    server = create_mcp_server(
        None, discoverer, None, None, None, None, None,
        lambda limit: [record],
    )
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "dynamic_executable_profiles" in names
    assert "dynamic_executable_profile_readiness" in names
    for name in (
        "register_dynamic_executable_profile", "arm_dynamic_executable_profile",
        "activate_dynamic_executable_profile", "execute_dynamic_executable_profile",
        "grant_dynamic_executable_profile",
    ):
        assert name not in names


def test_dynamic_registry_module_does_not_import_planner_executor_grants_or_broker():
    source = Path(app_module.__file__).with_name("dynamic_executable_profiles.py").read_text()
    for forbidden in (
        "plan_device_command", "build_safe_control_session", "control_execution",
        "ControlGrantStore", "operator_control", "execute_control_command",
    ):
        assert forbidden not in source


def test_dynamic_profile_readiness_is_current_only_with_matching_live_baseline():
    contracts, bindings = registration_context()
    record = build_dynamic_executable_profile_record(
        contracts.contracts[0], bindings.bindings[0],
        registered_at="2026-09-28T19:46:00+00:00",
    ).model_dump(mode="json")
    result = assess_dynamic_executable_profile_readiness(
        [record], contracts, bindings
    )
    assert result.profile_count == 1
    assert result.current_count == 1
    assert result.blocked_count == 0
    item = result.profiles[0]
    assert item.current is True
    assert item.current_registration_contract is True
    assert item.evidence_match is True
    assert item.structural_match is True
    assert item.runtime_baseline_ready is True
    assert item.runtime_baseline_matches_registered_state is True
    assert item.execution_lookup_linked is False
    assert item.execution_link_supported is False
    assert item.control_authority_granted is False


def test_dynamic_profile_readiness_blocks_live_baseline_drift():
    contracts, bindings = registration_context()
    record = build_dynamic_executable_profile_record(
        contracts.contracts[0], bindings.bindings[0],
        registered_at="2026-09-28T19:46:00+00:00",
    ).model_dump(mode="json")
    drifted = bind_executable_profile_runtime_baselines(
        contracts, {"switch-dynamic-test": live_snapshot(False)}
    )
    result = assess_dynamic_executable_profile_readiness(
        [record], contracts, drifted
    )
    item = result.profiles[0]
    assert item.current is False
    assert item.runtime_baseline_ready is True
    assert item.runtime_baseline_matches_registered_state is False
    assert any("baseline" in blocker.lower() for blocker in item.blockers)
    assert result.current_count == 0 and result.blocked_count == 1


def test_dynamic_profile_readiness_blocks_structural_drift():
    contracts, bindings = registration_context()
    record = build_dynamic_executable_profile_record(
        contracts.contracts[0], bindings.bindings[0],
        registered_at="2026-09-28T19:46:00+00:00",
    ).model_dump(mode="json")
    record["profile"]["target_parameters"] = {"on": True}
    result = assess_dynamic_executable_profile_readiness(
        [record], contracts, bindings
    )
    item = result.profiles[0]
    assert item.current is False
    assert item.structural_match is False
    assert any("structure" in blocker.lower() for blocker in item.blockers)


def test_dynamic_profile_readiness_rest_surface_is_get_only(monkeypatch):
    contracts, bindings = registration_context()
    record = build_dynamic_executable_profile_record(
        contracts.contracts[0], bindings.bindings[0],
        registered_at="2026-09-28T19:46:00+00:00",
    ).model_dump(mode="json")

    async def context():
        return contracts, bindings

    monkeypatch.setattr(app_module, "_current_executable_registration_context", context)
    monkeypatch.setattr(
        app_module.STORE, "dynamic_executable_profiles",
        lambda *, limit=1000: [record],
    )
    with TestClient(app) as client:
        response = client.get("/dynamic-executable-profile-readiness")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    payload = response.json()
    assert payload["profile_count"] == 1
    assert payload["current_count"] == 1
    assert payload["execution_lookup_linked"] is False
    assert payload["execution_link_supported"] is False
    assert set(schema["paths"]["/dynamic-executable-profile-readiness"]) == {"get"}
    assert "/operator/dynamic-executable-profile-readiness" not in schema["paths"]


def test_dynamic_profile_readiness_module_has_no_execution_authority_imports():
    source = Path(app_module.__file__).with_name("dynamic_profile_readiness.py").read_text()
    for forbidden in (
        "plan_device_command", "build_safe_control_session", "control_execution",
        "ControlGrantStore", "operator_control", "execute_control_command",
        "save_dynamic_executable_profile",
    ):
        assert forbidden not in source
