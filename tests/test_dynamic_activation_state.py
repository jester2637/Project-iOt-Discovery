from __future__ import annotations

import pytest

from iot_discovery.control_sessions import SafeControlProfile
from iot_discovery.dynamic_activation_state import (
    CurrentDynamicActivationState,
    build_dynamic_activation_event,
    build_dynamic_activation_ledger_view,
    current_activation_states,
)
from iot_discovery.dynamic_execution_links import DynamicExecutionLinkEvent
from iot_discovery.dynamic_physical_control_authorization import (
    CurrentDynamicPhysicalControlTransitionState,
)


def _profile(profile_id: str = "dynamic-test") -> SafeControlProfile:
    return SafeControlProfile(
        profile_id=profile_id,
        display_name="Dynamic test profile",
        device_id="device-1",
        adapter_id="kasa-local",
        operation="power.set",
        state_provider_id="kasa-local",
        target_parameters={"on": False},
        expected_ip="192.0.2.10",
        expected_mac="00:11:22:33:44:55",
        expected_model="TEST",
        required_capabilities={"kasa.local", "power.switch"},
        required_state={"power.on": True},
    )


def _link(
    profile: SafeControlProfile,
    *,
    event_id: int = 10,
    action: str = "linked",
    fingerprint: str = "link-evidence-a",
) -> DynamicExecutionLinkEvent:
    return DynamicExecutionLinkEvent(
        event_id=event_id,
        recorded_at="2026-09-30T12:00:00+00:00",
        profile_id=profile.profile_id,
        action=action,
        evidence_fingerprint=fingerprint,
        dynamic_profile_current=True,
        profile=profile,
        execution_lookup_linked=(action == "linked"),
    )


def _transition(
    profile: SafeControlProfile,
    *,
    event_id: int = 20,
    link_event_id: int = 10,
    transition_authorized: bool = True,
    quarantine_release_recorded: bool = True,
    current_link_binding: bool = True,
) -> CurrentDynamicPhysicalControlTransitionState:
    return CurrentDynamicPhysicalControlTransitionState(
        profile_id=profile.profile_id,
        event_id=event_id,
        link_event_id=link_event_id,
        current_link_event_id=link_event_id,
        current_link_binding=current_link_binding,
        transition_authorized=transition_authorized,
        quarantine_release_recorded=quarantine_release_recorded,
        runtime_quarantine_enforced=True,
    )


def _closed_safety() -> dict[str, bool]:
    return {
        "physical_control_enabled": False,
        "control_scopes_empty": True,
        "operator_broker_enabled": False,
        "operator_lease_active": False,
        "control_credential_configured": False,
        "provider_executor_enabled": False,
    }


def _prior_state_from_event(event, *, activation_recorded: bool | None = None):
    return CurrentDynamicActivationState(
        profile_id=event.profile_id,
        event_id=event.event_id,
        link_event_id=event.link_event_id,
        current_link_event_id=event.link_event_id,
        transition_event_id=event.transition_event_id,
        current_transition_event_id=event.transition_event_id,
        current_link_binding=True,
        current_transition_binding=True,
        arm_recorded=event.arm_recorded,
        activation_recorded=(
            event.activation_recorded if activation_recorded is None else activation_recorded
        ),
    )


def test_arm_metadata_is_non_authoritative_and_requires_closed_safety() -> None:
    profile = _profile()
    event = build_dynamic_activation_event(
        profile,
        _link(profile),
        _transition(profile),
        action="arm_recorded",
        recorded_at="2026-09-30T12:01:00+00:00",
        **_closed_safety(),
    )

    assert event.arm_recorded is True
    assert event.activation_recorded is False
    assert event.runtime_quarantine_enforced is True
    assert event.physical_control_transition_performed is False
    assert event.control_authority_granted is False
    assert event.device_mutation_performed is False

    unsafe = _closed_safety()
    unsafe["provider_executor_enabled"] = True
    with pytest.raises(ValueError, match="every physical-control safety gate"):
        build_dynamic_activation_event(
            profile,
            _link(profile),
            _transition(profile),
            action="arm_recorded",
            recorded_at="2026-09-30T12:01:01+00:00",
            **unsafe,
        )


def test_forward_activation_requires_current_release_and_current_arm() -> None:
    profile = _profile()
    link = _link(profile)
    transition = _transition(profile)

    with pytest.raises(ValueError, match="requires current arm metadata"):
        build_dynamic_activation_event(
            profile,
            link,
            transition,
            action="activation_recorded",
            recorded_at="2026-09-30T12:02:00+00:00",
            **_closed_safety(),
        )

    arm = build_dynamic_activation_event(
        profile,
        link,
        transition,
        action="arm_recorded",
        recorded_at="2026-09-30T12:02:01+00:00",
        **_closed_safety(),
    ).model_copy(update={"event_id": 1})

    activation = build_dynamic_activation_event(
        profile,
        link,
        transition,
        action="activation_recorded",
        recorded_at="2026-09-30T12:02:02+00:00",
        prior_event=arm,
        **_closed_safety(),
    )
    assert activation.arm_recorded is True
    assert activation.activation_recorded is True
    assert activation.control_authority_granted is False

    not_released = _transition(profile, quarantine_release_recorded=False)
    with pytest.raises(ValueError, match="quarantine-release"):
        build_dynamic_activation_event(
            profile,
            link,
            not_released,
            action="arm_recorded",
            recorded_at="2026-09-30T12:02:03+00:00",
            **_closed_safety(),
        )


def test_activation_requires_arm_bound_to_same_link_and_transition_evidence() -> None:
    profile = _profile()
    link = _link(profile)
    transition = _transition(profile)
    arm = build_dynamic_activation_event(
        profile,
        link,
        transition,
        action="arm_recorded",
        recorded_at="2026-09-30T12:03:00+00:00",
        **_closed_safety(),
    ).model_copy(update={"event_id": 1})

    relink = _link(profile, event_id=11, fingerprint="link-evidence-b")
    relink_transition = _transition(profile, event_id=21, link_event_id=11)
    with pytest.raises(ValueError, match="Arm metadata is stale"):
        build_dynamic_activation_event(
            profile,
            relink,
            relink_transition,
            action="activation_recorded",
            recorded_at="2026-09-30T12:03:01+00:00",
            prior_event=arm,
            **_closed_safety(),
        )

    changed_transition = _transition(profile, event_id=21, link_event_id=10)
    with pytest.raises(ValueError, match="physical-transition evidence"):
        build_dynamic_activation_event(
            profile,
            link,
            changed_transition,
            action="activation_recorded",
            recorded_at="2026-09-30T12:03:02+00:00",
            prior_event=arm,
            **_closed_safety(),
        )


def test_clear_sequence_is_fail_closed_and_remains_metadata_only() -> None:
    profile = _profile()
    link = _link(profile)
    transition = _transition(profile)
    arm = build_dynamic_activation_event(
        profile,
        link,
        transition,
        action="arm_recorded",
        recorded_at="2026-09-30T12:04:00+00:00",
        **_closed_safety(),
    ).model_copy(update={"event_id": 1})
    activation = build_dynamic_activation_event(
        profile,
        link,
        transition,
        action="activation_recorded",
        recorded_at="2026-09-30T12:04:01+00:00",
        prior_event=arm,
        **_closed_safety(),
    ).model_copy(update={"event_id": 2})

    with pytest.raises(ValueError, match="cleared before arm"):
        build_dynamic_activation_event(
            profile,
            link,
            transition,
            action="arm_cleared",
            recorded_at="2026-09-30T12:04:02+00:00",
            prior_event=activation,
            **_closed_safety(),
        )

    drifted_transition = _transition(
        profile,
        event_id=21,
        transition_authorized=False,
        quarantine_release_recorded=False,
        current_link_binding=False,
    )
    activation_cleared = build_dynamic_activation_event(
        profile,
        link,
        drifted_transition,
        action="activation_cleared",
        recorded_at="2026-09-30T12:04:03+00:00",
        prior_event=activation,
        **_closed_safety(),
    ).model_copy(update={"event_id": 3})
    assert activation_cleared.arm_recorded is True
    assert activation_cleared.activation_recorded is False

    arm_cleared = build_dynamic_activation_event(
        profile,
        link,
        drifted_transition,
        action="arm_cleared",
        recorded_at="2026-09-30T12:04:04+00:00",
        prior_event=activation_cleared,
        **_closed_safety(),
    )
    assert arm_cleared.arm_recorded is False
    assert arm_cleared.activation_recorded is False
    assert arm_cleared.control_authority_granted is False


def test_current_state_fails_closed_on_relink_or_transition_drift() -> None:
    profile = _profile()
    link = _link(profile)
    transition = _transition(profile)
    arm = build_dynamic_activation_event(
        profile,
        link,
        transition,
        action="arm_recorded",
        recorded_at="2026-09-30T12:05:00+00:00",
        **_closed_safety(),
    ).model_copy(update={"event_id": 1})
    rows = [arm.model_dump(mode="json")]

    state = current_activation_states(
        rows,
        {profile.profile_id: link},
        {profile.profile_id: transition},
    )[profile.profile_id]
    assert state.arm_recorded is True
    assert state.activation_recorded is False

    relink = _link(profile, event_id=11, fingerprint="link-evidence-b")
    relinked_state = current_activation_states(
        rows,
        {profile.profile_id: relink},
        {profile.profile_id: transition},
    )[profile.profile_id]
    assert relinked_state.current_link_binding is False
    assert relinked_state.arm_recorded is False

    drifted_transition = _transition(profile, event_id=21, link_event_id=10)
    drifted_state = current_activation_states(
        rows,
        {profile.profile_id: link},
        {profile.profile_id: drifted_transition},
    )[profile.profile_id]
    assert drifted_state.current_transition_binding is False
    assert drifted_state.arm_recorded is False


def test_ledger_counts_only_current_bound_metadata() -> None:
    profile = _profile()
    link = _link(profile)
    transition = _transition(profile)
    arm = build_dynamic_activation_event(
        profile,
        link,
        transition,
        action="arm_recorded",
        recorded_at="2026-09-30T12:06:00+00:00",
        **_closed_safety(),
    ).model_copy(update={"event_id": 1})
    activation = build_dynamic_activation_event(
        profile,
        link,
        transition,
        action="activation_recorded",
        recorded_at="2026-09-30T12:06:01+00:00",
        prior_event=arm,
        **_closed_safety(),
    ).model_copy(update={"event_id": 2})
    rows = [arm.model_dump(mode="json"), activation.model_dump(mode="json")]

    view = build_dynamic_activation_ledger_view(
        rows,
        {profile.profile_id: link},
        {profile.profile_id: transition},
    )
    assert view.event_count == 2
    assert view.armed_profile_count == 1
    assert view.activation_recorded_count == 1
    assert view.metadata_only is True
    assert view.control_authority_granted is False

    revoked_transition = _transition(
        profile,
        event_id=21,
        transition_authorized=False,
        quarantine_release_recorded=False,
        current_link_binding=False,
    )
    stale_view = build_dynamic_activation_ledger_view(
        rows,
        {profile.profile_id: link},
        {profile.profile_id: revoked_transition},
    )
    assert stale_view.armed_profile_count == 0
    assert stale_view.activation_recorded_count == 0
