from fastapi.testclient import TestClient

from iot_discovery.app import app


def dashboard_assets():
    with TestClient(app) as client:
        return (
            client.get("/").text,
            client.get("/static/app.js").text,
            client.get("/static/styles.css").text,
        )


def test_control_center_renders_dynamic_inventory_domains():
    page, script, styles = dashboard_assets()
    assert 'id="controlDomainCards"' in page
    assert "Logical control domains" in page
    assert "function renderControlCenter()" in script
    assert "Object.entries(inventory.domain_counts || {})" in script
    assert "control_domain:${domain}" in script
    assert "control-domain-grid" in styles
    assert "control-domain-card" in styles


def test_device_rows_surface_control_domain_review_and_live_state():
    _, script, styles = dashboard_assets()
    assert "controlInventoryDevice(device.id)" in script
    assert "reviewed_operations" in script
    assert "controlStateSummary(device.id)" in script
    assert "control-domain-chip" in styles
    assert "reviewed-control-chip" in styles


def test_control_center_filtering_is_read_only_local_ui_behavior():
    _, script, _ = dashboard_assets()
    start = script.index("function renderControlCenter()")
    end = script.index("function matchesFilter", start)
    block = script[start:end]
    assert "renderDevices()" in block
    assert "state.filter" in block
    assert "fetch(" not in block
    assert "/execute" not in block
    assert "control-grant" not in block
