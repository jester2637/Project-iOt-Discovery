from pathlib import Path


STATIC_JS = Path(__file__).parents[1] / "src" / "iot_discovery" / "static" / "app.js"


def test_dashboard_fetches_capability_contract():
    source = STATIC_JS.read_text(encoding="utf-8")
    assert "/capability-contract" in source
    assert "Control readiness" in source
    assert "Matched adapters" in source
    assert "Normalized capability contract" in source


def test_dashboard_exposes_read_only_adapter_probe():
    source = STATIC_JS.read_text(encoding="utf-8")
    assert "Probe adapters (read-only)" in source
    assert "/probe-adapters" in source


def test_dashboard_exposes_read_only_upnp_state_and_policy():
    source = STATIC_JS.read_text(encoding="utf-8")
    assert "Read UPnP AV state" in source
    assert "/adapters/upnp-av/state" in source
    assert "/control-policy" in source
    assert "Writes disabled by policy" in source


def test_dashboard_exposes_dry_run_command_planner():
    source = STATIC_JS.read_text(encoding="utf-8")
    assert "Command planner (dry-run only)" in source
    assert "/command-plan" in source
    assert "Plan command" in source
