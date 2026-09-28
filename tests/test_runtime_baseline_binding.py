from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from iot_discovery import app as app_module
from iot_discovery.app import app
from iot_discovery.executable_profile_registration import build_executable_profile_registration_contracts
from iot_discovery.live_state import DeviceLiveState, LiveStateField
from iot_discovery.promotion_proposals import ExecutableProfilePromotionProposal
from iot_discovery.promotion_record_readiness import (
    InertPromotionRecordReadiness,
    InertPromotionRecordReadinessSet,
)
from iot_discovery.promotion_records import build_inert_promotion_record
from iot_discovery.runtime_baseline_binding import bind_executable_profile_runtime_baselines


def record():
    proposal = ExecutableProfilePromotionProposal(
        promotion_proposal_id="promotion-baseline-test",
        inactive_profile_id="inactive-baseline-test",
        proposal_id="reviewed-baseline-test",
        activation_decision_id=41,
        activation_evidence_fingerprint="d" * 64,
        device_id="switch-baseline-test",
        device_name="Baseline Switch",
        adapter_id="kasa-local",
        operation="power.set",
        protocol="kasa",
        state_provider_id="kasa-local",
        expected_ip="192.168.99.91",
        expected_mac="aa:bb:cc:dd:ee:91",
        expected_model="HS200",
        required_capabilities=["kasa.local", "power.switch"],
        required_state_keys=["power.on"],
        target_parameters={"on": False},
        recovery_shape=[{"operation": "power.set", "parameter_keys": ["on"]}],
    )
    return build_inert_promotion_record(
        proposal, recorded_at="2026-09-28T19:30:00+00:00"
    ).model_dump(mode="json")


def readiness():
    r = record()
    item = InertPromotionRecordReadiness(
        record_id=r["record_id"], promotion_proposal_id=r["promotion_proposal_id"],
        inactive_profile_id=r["inactive_profile_id"], device_id=r["device_id"],
        device_name=r["device_name"], adapter_id=r["adapter_id"], operation=r["operation"],
        current=True, structural_match=True, blockers=[],
    )
    return InertPromotionRecordReadinessSet(
        record_count=1, current_count=1, blocked_count=0, records=[item]
    )


def snapshot(*, fresh=True, source="kasa-local", value=True):
    observed = datetime(2026, 9, 28, 19, 30, tzinfo=timezone.utc)
    field = LiveStateField(
        value=value, source=source, observed_at=observed,
        stale_after_seconds=300, age_seconds=5 if fresh else 600, fresh=fresh,
    )
    return DeviceLiveState(
        device_id="switch-baseline-test", available=True, updated_at=observed,
        fields={"power.on": field}, fresh_fields=int(fresh), stale_fields=int(not fresh),
    )


def contracts():
    return build_executable_profile_registration_contracts([record()], readiness())


def test_fresh_expected_source_binds_transient_runtime_baseline():
    result = bind_executable_profile_runtime_baselines(
        contracts(), {"switch-baseline-test": snapshot(value=True)}
    )
    assert result.binding_count == 1 and result.ready_count == 1 and result.blocked_count == 0
    binding = result.bindings[0]
    assert binding.binding_ready is True
    assert binding.bound_state_values == {"power.on": True}
    assert binding.fields[0].fresh is True
    assert binding.fields[0].source_matches is True
    assert binding.read_only_transient is True
    assert binding.baseline_persisted is False
    assert binding.executable_profile_registered is False
    assert binding.command_planned is False
    assert binding.activation_supported is False
    assert binding.control_authority_granted is False


def test_stale_wrong_source_or_missing_state_fails_closed():
    stale = bind_executable_profile_runtime_baselines(
        contracts(), {"switch-baseline-test": snapshot(fresh=False)}
    ).bindings[0]
    assert stale.binding_ready is False and stale.bound_state_values == {}
    assert any("stale" in item.lower() for item in stale.blockers)

    wrong = bind_executable_profile_runtime_baselines(
        contracts(), {"switch-baseline-test": snapshot(source="other-provider")}
    ).bindings[0]
    assert wrong.binding_ready is False and wrong.bound_state_values == {}
    assert any("source mismatch" in item.lower() for item in wrong.blockers)

    missing = bind_executable_profile_runtime_baselines(contracts(), {}).bindings[0]
    assert missing.binding_ready is False and missing.bound_state_values == {}
    assert any("snapshot" in item.lower() for item in missing.blockers)


def test_successful_binding_satisfies_only_runtime_baseline_registration_prerequisite():
    r = record(); base = contracts()
    binding = bind_executable_profile_runtime_baselines(
        base, {"switch-baseline-test": snapshot(value=False)}
    ).bindings[0]
    status = {binding.promotion_record_id: (binding.binding_ready, "Fresh normalized runtime baseline is bound transiently.")}
    contract = build_executable_profile_registration_contracts(
        [r], readiness(), baseline_status=status
    ).contracts[0]
    items = {item.key: item for item in contract.prerequisites}
    assert items["registration.runtime_baseline_binding"].implemented is True
    assert items["registration.runtime_baseline_binding"].satisfied is True
    assert items["registration.explicit_operator_authorization"].satisfied is False
    assert items["registration.dynamic_registry"].satisfied is False
    assert contract.registration_supported is False
    assert contract.registration_ready is False
    assert contract.executable_profile_registered is False


def test_baseline_binding_module_has_no_persistence_planner_executor_or_registry_imports():
    source = Path(app_module.__file__).with_name("runtime_baseline_binding.py").read_text()
    for forbidden in (
        "SQLiteStore", "from .persistence", "import persistence",
        "control_sessions", "_PROFILES", "plan_device_command",
        "execute_control_command", "ControlGrantStore",
    ):
        assert forbidden not in source


def test_rest_baseline_binding_surface_is_get_only(monkeypatch):
    base = contracts()
    bindings = bind_executable_profile_runtime_baselines(
        base, {"switch-baseline-test": snapshot(value=True)}
    )

    async def context():
        return base, bindings

    monkeypatch.setattr(app_module, "_current_executable_registration_context", context)
    with TestClient(app) as client:
        response = client.get("/inactive-control-profile-runtime-baseline-bindings")
        schema = client.get("/openapi.json").json()
    assert response.status_code == 200
    assert response.json()["ready_count"] == 1
    assert set(schema["paths"]["/inactive-control-profile-runtime-baseline-bindings"]) == {"get"}
    assert "/operator/inactive-control-profile-runtime-baseline-bindings" not in schema["paths"]
