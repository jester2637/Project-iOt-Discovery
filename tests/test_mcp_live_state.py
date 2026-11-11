import asyncio

from iot_discovery.live_state import LiveStateStore
from iot_discovery.mcp_api import create_mcp_server
from iot_discovery.registry import DeviceRegistry


async def _discoverer(sources, timeout, trigger):
    return {}


def test_mcp_exposes_read_only_live_state_tools():
    server = create_mcp_server(DeviceRegistry(), _discoverer, LiveStateStore())
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert "get_live_state" in names
    assert "list_live_state" in names
    assert "discovery_sources" in names
    assert "command_planners" in names
    assert "registry_integrity" in names
    assert "device_identity_integrity" in names
    assert "vendor_cloud_providers" in names
    assert "vendor_cloud_inventory" in names
    assert "adapter_runtime" in names
    assert "control_executors" in names
    assert "control_readiness" in names
    assert "state_providers" in names
    assert "get_provider_state" in names
    assert "set_live_state" not in names
    assert "execute_kasa_command" not in names
    assert "set_provider_state" not in names
    assert "issue_control_grant" not in names
    assert "execute_control_command" not in names


def test_mcp_safe_control_session_surface_is_planning_only():
    server = create_mcp_server(DeviceRegistry(), _discoverer, LiveStateStore())
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert "control_session_profiles" in names
    assert "plan_control_session" in names
    assert "arm_control_session" not in names
    assert "execute_control_session" not in names
    assert "disarm_control_session" not in names


def test_mcp_does_not_expose_operator_control_broker():
    server = create_mcp_server(DeviceRegistry(), _discoverer, LiveStateStore())
    tools = asyncio.run(server.list_tools())
    names = {tool.name for tool in tools}
    assert "operator_execute_safe_control" not in names
    assert "execute_operator_control" not in names
    assert "operator_control_grant" not in names
