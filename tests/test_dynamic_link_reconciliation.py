import asyncio

import pytest

from iot_discovery.control_sessions import SafeControlProfile
from iot_discovery.dynamic_execution_links import build_dynamic_execution_link_event
from iot_discovery.dynamic_link_reconciliation import assess_dynamic_link_reconciliation
from iot_discovery.dynamic_profile_readiness import (
    DynamicExecutableProfileReadiness,
    DynamicExecutableProfileReadinessSet,
)
from iot_discovery.mcp_api import create_mcp_server


PROFILE_ID = "dynamic-reconcile-test"


def readiness(*, current=True):
    item = DynamicExecutableProfileReadiness(
        profile_id=PROFILE_ID,
        registration_contract_id="registration-reconcile-test",
        promotion_record_id="promotion-reconcile-test",
        candidate_profile_id="candidate-reconcile-test",
        device_id="switch-reconcile-test",
        adapter_id="kasa-local",
        operation="power.set",
        current_registration_contract=current,
        evidence_match=current,
        structural_match=current,        runtime_baseline_ready=current,
        runtime_baseline_matches_registered_state=current,
        blockers=[] if current else ["dynamic profile drift"],
        current=current,
    )
    return DynamicExecutableProfileReadinessSet(
        profile_count=1,
        current_count=int(current),
        blocked_count=int(not current),
        profiles=[item],
    )


def assess(*, current=True, runtime=True, ledger=True, **overrides):
    kwargs = dict(
        runtime_linked_profile_ids={PROFILE_ID} if runtime else set(),
        ledger_linked_profile_ids={PROFILE_ID} if ledger else set(),
        physical_control_enabled=False,
        control_scopes_empty=True,
        operator_broker_enabled=False,
        operator_lease_active=False,
        control_credential_configured=False,
        provider_executor_enabled_by_adapter={"kasa-local": False},
    )
    kwargs.update(overrides)
    return assess_dynamic_link_reconciliation(readiness(current=current), **kwargs)


def test_healthy_runtime_and_ledger_link_remains_healthy():
    result = assess()
    assert result.healthy_count == 1
    assert result.revoke_runtime_count == 0
    assert result.close_ledger_count == 0
    assert result.can_create_links is False
    assert result.control_authority_granted is False


def test_stale_dynamic_profile_revokes_runtime_and_closes_ledger():
    result = assess(current=False)
    item = result.items[0]
    assert item.should_revoke_runtime is True
    assert item.should_close_ledger is True
    assert "dynamic profile drift" in item.reasons


def test_runtime_orphan_is_revoked_without_creating_ledger_link():
    result = assess(runtime=True, ledger=False)
    item = result.items[0]
    assert item.should_revoke_runtime is True
    assert item.should_close_ledger is False
    assert any("without a current linked ledger state" in reason for reason in item.reasons)


def test_ledger_orphan_is_closed_without_relinking_runtime():
    result = assess(runtime=False, ledger=True)
    item = result.items[0]
    assert item.should_revoke_runtime is False
    assert item.should_close_ledger is True
    assert any("runtime lookup is not linked" in reason for reason in item.reasons)


def test_open_safety_gate_revokes_link_fail_closed():
    result = assess(control_credential_configured=True)
    item = result.items[0]
    assert item.safety_closed is False
    assert item.should_revoke_runtime is True
    assert item.should_close_ledger is True
    assert any("credential" in reason for reason in item.reasons)


def test_provider_write_gate_revokes_link_fail_closed():
    result = assess(provider_executor_enabled_by_adapter={"kasa-local": True})
    item = result.items[0]
    assert item.safety_closed is False
    assert item.should_revoke_runtime is True
    assert item.should_close_ledger is True
    assert any("provider write gate" in reason for reason in item.reasons)


def test_reconciler_unlink_event_can_record_stale_or_missing_readiness():
    profile = SafeControlProfile(
        profile_id=PROFILE_ID,
        display_name="Reconcile test",
        device_id="switch-reconcile-test",
        adapter_id="kasa-local",
        operation="power.set",
        target_parameters={"on": False},
        required_state={"power.on": True},
    )
    event = build_dynamic_execution_link_event(        profile,
        None,
        action="unlinked",
        recorded_at="2026-09-29T12:00:00+00:00",
        physical_control_enabled=False,
        control_scopes_empty=True,
        operator_broker_enabled=False,
        operator_lease_active=False,
        control_credential_configured=False,
        provider_executor_enabled=False,
        actor="reconciler",
        reason="periodic: readiness missing",
    )
    assert event.action == "unlinked"
    assert event.actor == "reconciler"
    assert event.reason == "periodic: readiness missing"
    assert event.execution_lookup_linked is False
    assert event.physical_control_authority_granted is False


def test_link_still_requires_current_readiness_even_for_reconciler_actor():
    profile = SafeControlProfile(
        profile_id=PROFILE_ID,
        display_name="Reconcile test",
        device_id="switch-reconcile-test",
        adapter_id="kasa-local",
        operation="power.set",
        target_parameters={"on": False},
    )
    with pytest.raises(ValueError, match="readiness is not current"):
        build_dynamic_execution_link_event(
            profile,
            None,
            action="linked",
            recorded_at="2026-09-29T12:00:00+00:00",
            physical_control_enabled=False,
            control_scopes_empty=True,
            operator_broker_enabled=False,
            operator_lease_active=False,
            control_credential_configured=False,
            provider_executor_enabled=False,
            actor="reconciler",
        )


def test_mcp_exposes_reconciliation_assessment_read_only():
    async def discoverer(sources, timeout, trigger):
        return {}

    server = create_mcp_server(None, discoverer)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert "dynamic_executable_profile_execution_link_reconciliation" in names
    for forbidden in (
        "reconcile_dynamic_executable_profile_execution_links",
        "auto_link_dynamic_executable_profile",
        "execute_dynamic_executable_profile",
    ):
        assert forbidden not in names
