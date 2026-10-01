import asyncio

import pytest

from iot_discovery.control_authorization import ControlAuthorization
from iot_discovery.control_execution import execute_control_command
from iot_discovery.dynamic_provider_write_authorization import (
    DynamicProviderWriteAuthorization,
)
from iot_discovery.executor_authorization import (
    DynamicExecutorAuthorizationNotReady,
    executor_authorization_mode,
    require_executor_authorization,
)
from iot_discovery.models import DeviceRecord


def _device() -> DeviceRecord:
    return DeviceRecord(
        id="device-1",
        names={"Test Switch"},
        capabilities={"kasa.local", "power.switch"},
    )


def _legacy() -> ControlAuthorization:
    return ControlAuthorization(
        device_id="device-1",
        adapter_id="kasa-local",
        operation="power.set",
        allowed=True,
        token_configured=True,
        token_valid=True,
        policy_enabled=True,
        device_allowed=True,
        adapter_allowed=True,
        operation_allowed=True,
    )


def _dynamic(**updates) -> DynamicProviderWriteAuthorization:
    base = DynamicProviderWriteAuthorization(
        profile_id="dynamic-test",
        execution_admission_event_id=80,
        execution_admission_evidence_fingerprint="admission-evidence",
        scoped_grant_event_id=70,
        scoped_session_event_id=60,
        device_id="device-1",
        adapter_id="kasa-local",
        operation="power.set",
        parameters={"on": False},
        intent_digest="intent-evidence",
        provider_executor_implemented=True,
        exact_binding=True,
        authorization_prepared=True,
    )
    return base.model_copy(update=updates)


def _enable_legacy_policy(monkeypatch) -> None:
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "1")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ADAPTERS", "kasa-local")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_OPERATIONS", "power.set")
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_DEVICES", "device-1")


def test_executor_authorization_mode_distinguishes_paths() -> None:
    assert executor_authorization_mode(_legacy()) == "legacy"
    assert executor_authorization_mode(_dynamic()) == "dynamic"


def test_legacy_guard_preserves_global_policy_recheck(monkeypatch) -> None:
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_ENABLED", "0")
    with pytest.raises(PermissionError, match="disabled by default"):
        require_executor_authorization(
            _legacy(), _device(), "kasa-local", "power.set", {"on": False}
        )


def test_legacy_guard_allows_existing_authorization_contract(monkeypatch) -> None:
    _enable_legacy_policy(monkeypatch)
    assert require_executor_authorization(
        _legacy(), _device(), "kasa-local", "power.set", {"on": False}
    ) == "legacy"


def test_dynamic_guard_requires_exact_parameters_before_authority_checks() -> None:
    with pytest.raises(PermissionError, match="different parameters"):
        require_executor_authorization(
            _dynamic(), _device(), "kasa-local", "power.set", {"on": True}
        )


def test_dynamic_guard_stays_preparation_only_even_if_legacy_policy_is_open(monkeypatch) -> None:
    _enable_legacy_policy(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")
    with pytest.raises(
        DynamicExecutorAuthorizationNotReady,
        match="preparation-only",
    ):
        require_executor_authorization(
            _dynamic(), _device(), "kasa-local", "power.set", {"on": False}
        )


def test_dynamic_guard_rejects_generic_policy_reuse_flag() -> None:
    with pytest.raises(
        DynamicExecutorAuthorizationNotReady,
        match="must not reuse the generic control policy",
    ):
        require_executor_authorization(
            _dynamic(generic_control_policy_reuse_allowed=True),
            _device(),
            "kasa-local",
            "power.set",
            {"on": False},
        )


def test_execute_control_command_never_dispatches_v21_dynamic_authorization(monkeypatch) -> None:
    from iot_discovery import kasa_runtime

    _enable_legacy_policy(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")

    async def should_not_execute(*args, **kwargs):
        raise AssertionError("provider executor must not receive v21 dynamic authorization")

    monkeypatch.setattr(kasa_runtime, "execute_kasa_command", should_not_execute)

    with pytest.raises(
        DynamicExecutorAuthorizationNotReady,
        match="preparation-only",
    ):
        asyncio.run(
            execute_control_command(
                _device(),
                "kasa-local",
                "power.set",
                {"on": False},
                authorization=_dynamic(),
            )
        )


def test_v22_hard_stop_blocks_forged_dynamic_execution_flags(monkeypatch) -> None:
    from iot_discovery import kasa_runtime

    _enable_legacy_policy(monkeypatch)
    monkeypatch.setenv("IOT_DISCOVERY_KASA_WRITE_ENABLED", "1")

    async def should_not_execute(*args, **kwargs):
        raise AssertionError("v22 hard stop must prevent provider dispatch")

    monkeypatch.setattr(kasa_runtime, "execute_kasa_command", should_not_execute)

    forged = _dynamic(
        provider_write_allowed=True,
        execution_supported=True,
        execution_authority_available=True,
        control_authority_granted=True,
    )
    with pytest.raises(
        DynamicExecutorAuthorizationNotReady,
        match="not enabled in v22",
    ):
        asyncio.run(
            execute_control_command(
                _device(),
                "kasa-local",
                "power.set",
                {"on": False},
                authorization=forged,
            )
        )
