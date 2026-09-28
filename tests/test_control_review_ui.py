from fastapi.testclient import TestClient

from iot_discovery.app import app


def dashboard_assets():
    with TestClient(app) as client:
        return (
            client.get("/static/app.js").text,
            client.get("/static/operator.js").text,
            client.get("/static/styles.css").text,
        )


def test_dashboard_surfaces_review_ledger_status_and_actions():
    script, operator_script, styles = dashboard_assets()
    assert 'fetch("/control-review-candidates")' in script
    assert 'fetch("/control-profile-proposals")' in script
    assert 'fetch("/control-profile-target-contracts")' in script
    assert "state.controlReviewQueue" in script
    assert "state.controlProfileProposals" in script
    assert "state.controlTargetContracts" in script
    assert "Human approved" in script
    assert "Review stale" in script
    assert "Approve evidence" in script
    assert "recordControlReviewDecision" in script
    assert "Structural proposal:" in script
    assert "target_parameters_selected" in script
    assert "Target contract:" in script
    assert "target_persisted" in script
    assert 'fetch("/operator/control-review-decisions"' in operator_script
    assert "recordControlReviewDecision: recordOperatorControlReviewDecision" in operator_script
    assert "control-review-card" in styles
    assert "review-decision-button" in styles
    assert "control-profile-proposal" in styles


def test_review_action_uses_operator_metadata_boundary_not_control_broker():
    script, operator_script, _ = dashboard_assets()
    start = operator_script.index("async function recordOperatorControlReviewDecision")
    end = operator_script.index("window.iotOperator", start)
    block = operator_script[start:end]
    assert "requireOperatorSessionContext" in block
    assert "requireOperatorControlContext" not in block
    assert "/operator/control-review-decisions" in block
    for token in ("/execute", "control-grant", "X-Control-Grant", "prepareSafeControl"):
        assert token not in block
    review_start = script.index("function renderControlReviewCandidates")
    review_end = script.index("function controlInventoryDevice", review_start)
    review_block = script[review_start:review_end]
    assert "profile_registered" in review_block
    assert "control_authority_granted" in review_block
    assert "will not enable device control" in review_block
