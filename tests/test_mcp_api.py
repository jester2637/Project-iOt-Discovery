from iot_discovery.mcp_api import _device_summary
from iot_discovery.models import DeviceRecord


def test_mcp_summary_includes_classification():
    device = DeviceRecord(
        id="device-1",
        names={"Master TV"},
        category="media",
        category_confidence=0.95,
        category_evidence=["capability:media.cast"],
    )
    summary = _device_summary(device)
    assert summary["category"] == "media"
    assert summary["category_confidence"] == 0.95
    assert summary["category_evidence"] == ["capability:media.cast"]
