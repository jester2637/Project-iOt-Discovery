from fastapi.testclient import TestClient

from iot_discovery.app import app


def dashboard_assets():
    with TestClient(app) as client:
        return client.get("/static/app.js").text, client.get("/static/styles.css").text


def test_dashboard_surfaces_read_only_review_queue():
    script, styles = dashboard_assets()
    assert 'fetch("/control-review-candidates")' in script
    assert "state.controlReviewQueue" in script
    assert "Ready for review" in script
    assert "Review candidate" in script
    assert "renderControlReviewCandidates" in script
    assert "control-review-card" in styles
    assert "review-candidate-chip" in styles


def test_review_detail_has_no_mutating_action():
    script, _ = dashboard_assets()
    start = script.index("function controlReviewCandidates")
    end = script.index("function controlInventoryDevice", start)
    block = script[start:end]
    assert "human review only" in block
    assert "<button" not in block
    for token in ("/execute", "control-grant", "create_control_profile", "arm_control"):
        assert token not in block
