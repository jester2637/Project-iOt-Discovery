import asyncio

import pytest

from iot_discovery import adapter_probes
from iot_discovery.adapter_probes import (
    AdapterProbeResult,
    ProbeStatus,
    has_adapter_probe,
    probe_adapter,
)
from iot_discovery.adapter_runtime import adapter_runtime_catalog
from iot_discovery.models import DeviceRecord


def test_adapter_runtime_matrix_matches_implemented_surfaces():
    rows = {item["id"]: item for item in adapter_runtime_catalog()}
    assert rows["upnp-av"]["probe_implemented"] is True
    assert rows["upnp-av"]["state_reader_implemented"] is True
    assert rows["upnp-av"]["command_planner_implemented"] is True
    assert rows["upnp-av"]["control_executor_implemented"] is True
    assert rows["upnp-av"]["control_executor_enabled"] is True
    assert rows["kasa-local"]["probe_implemented"] is True
    assert rows["kasa-local"]["state_reader_implemented"] is True
    assert rows["kasa-local"]["command_planner_implemented"] is True
    assert rows["kasa-local"]["control_executor_implemented"] is True
    assert rows["kasa-local"]["control_executor_enabled"] is False
    assert rows["lg-webos-ssap"]["probe_implemented"] is True
    assert rows["lg-webos-ssap"]["state_reader_implemented"] is True
    assert rows["lg-webos-ssap"]["command_planner_implemented"] is False
    assert rows["lg-webos-ssap"]["control_executor_implemented"] is False
    assert rows["lg-webos-ssap"]["control_executor_enabled"] is False
    assert rows["homekit-local"]["probe_implemented"] is False
    assert rows["homekit-local"]["state_reader_implemented"] is False
    assert rows["homekit-local"]["command_planner_implemented"] is False
    assert rows["homekit-local"]["control_executor_implemented"] is False
    assert rows["homekit-local"]["control_executor_enabled"] is False


def test_probe_registry_is_immutable():
    with pytest.raises(TypeError):
        adapter_probes._PROBE_TARGETS["new-adapter"] = (
            "iot_discovery.adapter_probes", "probe_upnp_av"
        )


def test_unimplemented_probe_fails_closed_without_network_access():
    device = DeviceRecord(id="homekit-1", capabilities={"homekit"})
    result = asyncio.run(
        probe_adapter(
            device,
            "homekit-local",
            evidence=["discovery:homekit"],
        )
    )
    assert result.adapter_id == "homekit-local"
    assert result.status == ProbeStatus.NOT_IMPLEMENTED
    assert result.read_only is True
    assert result.evidence == ["discovery:homekit"]


def test_registered_probe_dispatches_through_registry(monkeypatch):
    device = DeviceRecord(id="kasa-1", capabilities={"kasa.local"})

    async def fake_probe(target, timeout=3.0):
        assert target is device
        assert timeout == 4.0
        return AdapterProbeResult(
            adapter_id="kasa-local",
            status=ProbeStatus.VERIFIED,
            evidence=["test"],
        )

    monkeypatch.setattr(adapter_probes, "probe_kasa_local", fake_probe)
    result = asyncio.run(
        probe_adapter(device, "kasa-local", timeout=4.0)
    )
    assert has_adapter_probe("kasa-local") is True
    assert result.status == ProbeStatus.VERIFIED
