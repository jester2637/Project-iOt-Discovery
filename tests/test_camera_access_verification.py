from __future__ import annotations

import asyncio

import pytest

from iot_discovery.camera_access_verification import verify_camera_access
from iot_discovery.models import DeviceRecord, ServiceObservation


def run(coro):
    return asyncio.run(coro)


def _rtsp_camera(ip_address: str, port: int | None) -> DeviceRecord:
    services = []
    if port is not None:
        services.append(
            ServiceObservation(
                service_type="_rtsp._tcp.local.",
                host="camera.local",
                port=port,
            )
        )
    return DeviceRecord(
        id="camera-1",
        names={"Test Camera"},
        ip_addresses={ip_address},
        device_type="network_camera",
        category="security",
        category_confidence=0.99,
        capabilities={"camera.video", "camera.stream.rtsp"},
        services=services,
    )


async def _reachable_loopback_result():
    received = bytearray()
    closed = asyncio.Event()

    async def handler(reader, writer):
        try:
            data = await reader.read()
            received.extend(data)
        finally:
            writer.close()
            await writer.wait_closed()
            closed.set()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        result = await verify_camera_access(
            _rtsp_camera("127.0.0.1", port),
            timeout=1.0,
        )
        await asyncio.wait_for(closed.wait(), timeout=1.0)
        return result, bytes(received)
    finally:
        server.close()
        await server.wait_closed()


def test_reachable_advertised_loopback_endpoint_connects_without_protocol_data():
    result, received = run(_reachable_loopback_result())

    assert result.attempted_endpoints == 1
    assert result.reachable_endpoints == 1
    assert received == b""

    endpoint = result.results[0]
    assert endpoint.status == "reachable"
    assert endpoint.ip_address == "127.0.0.1"
    assert endpoint.tcp_connection_attempted is True
    assert endpoint.credentials_used is False
    assert endpoint.protocol_request_sent is False
    assert endpoint.stream_fetch_performed is False
    assert endpoint.device_mutation_performed is False
    assert "target:registry_ip" in endpoint.evidence
    assert "port:advertised_service" in endpoint.evidence
    assert "transport:tcp_connect_only" in endpoint.evidence


def test_public_ip_is_never_probed_even_when_port_is_advertised():
    result = run(
        verify_camera_access(
            _rtsp_camera("8.8.8.8", 554),
            timeout=0.2,
        )
    )

    assert result.attempted_endpoints == 0
    assert result.reachable_endpoints == 0
    assert result.results[0].status == "skipped"
    assert (
        "verification_skipped:no_registry_local_ip"
        in result.results[0].evidence
    )


def test_capability_without_advertised_port_is_never_guessed():
    result = run(
        verify_camera_access(
            _rtsp_camera("192.168.1.80", None),
            timeout=0.2,
        )
    )

    assert result.attempted_endpoints == 0
    assert result.results[0].status == "skipped"
    assert (
        "verification_skipped:no_advertised_port"
        in result.results[0].evidence
    )


def test_blink_vendor_cloud_path_is_skipped_without_outbound_request():
    blink = DeviceRecord(
        id="blink",
        names={"Blink Outdoor 4"},
        vendor="Blink",
        category="security",
        category_confidence=0.95,
    )

    result = run(verify_camera_access(blink, timeout=0.2))

    assert result.attempted_endpoints == 0
    assert result.reachable_endpoints == 0
    assert len(result.results) == 1

    path = result.results[0]
    assert path.protocol == "blink-cloud"
    assert path.status == "skipped"
    assert path.tcp_connection_attempted is False
    assert path.credentials_used is False
    assert path.protocol_request_sent is False
    assert path.stream_fetch_performed is False
    assert "verification_skipped:non_local_access_path" in path.evidence


@pytest.mark.parametrize("timeout", [0.1, 5.1])
def test_timeout_bounds_fail_closed(timeout):
    with pytest.raises(ValueError, match="timeout must be between"):
        run(
            verify_camera_access(
                _rtsp_camera("127.0.0.1", 554),
                timeout=timeout,
            )
        )


def test_non_camera_fails_closed():
    device = DeviceRecord(
        id="sensor",
        names={"Window Sensor"},
        category="security",
        category_confidence=0.9,
    )

    with pytest.raises(ValueError, match="not recognized as a camera"):
        run(verify_camera_access(device, timeout=0.2))
