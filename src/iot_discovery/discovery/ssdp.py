from __future__ import annotations

import asyncio
import base64
import socket
from urllib.parse import urlparse

from ..models import DiscoverySource, Observation, ServiceObservation

SSDP_TARGET = ("239.255.255.250", 1900)
SSDP_REQUEST = (
    "M-SEARCH * HTTP/1.1\r\n"
    "HOST: 239.255.255.250:1900\r\n"
    'MAN: "ssdp:discover"\r\n'
    "MX: 2\r\n"
    "ST: ssdp:all\r\n\r\n"
).encode()


def _decode_friendly_name(value: str | None) -> str | None:
    if not value:
        return None
    try:
        padded = value + "=" * (-len(value) % 4)
        decoded = base64.b64decode(padded, validate=True).decode("utf-8").strip()
        return decoded or None
    except (ValueError, UnicodeDecodeError):
        return None


def _infer_vendor(friendly: str | None, server: str | None) -> str | None:
    text = " ".join(value for value in (friendly, server) if value).lower()
    if "samsung" in text:
        return "Samsung"
    if "vizio" in text:
        return "Vizio"
    if "roku" in text:
        return "Roku"
    if "amazon" in text:
        return "Amazon"
    return None


def parse_packet(payload: bytes, peer_ip: str) -> Observation | None:
    text = payload.decode("utf-8", errors="replace")
    lines = [line.strip() for line in text.split("\r\n") if line.strip()]
    if not lines or "200 OK" not in lines[0]:
        return None

    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        headers[key.strip().lower()] = value.strip()

    usn = headers.get("usn")
    root_usn = usn.split("::", 1)[0].lower() if usn else None
    service_type = headers.get("st") or headers.get("nt") or "ssdp"
    service_lower = service_type.lower()
    location = headers.get("location")
    host = None
    if location:
        try:
            host = urlparse(location).hostname
        except ValueError:
            host = None

    friendly = _decode_friendly_name(headers.get("x-friendly-name"))
    names = {friendly} if friendly else set()
    server = headers.get("server")
    vendor = _infer_vendor(friendly, server)
    capabilities = {"upnp"}
    device_type = None
    if any(token in service_lower for token in ("mediarenderer", "avtransport", "renderingcontrol", "dial", "mdx")):
        device_type = "media_player"
    if "dial" in service_lower:
        capabilities.add("media.dial")
    if any(token in service_lower for token in ("mediarenderer", "avtransport", "renderingcontrol")):
        capabilities.add("media.upnp_renderer")
    if any(
        token in service_lower
        for token in (
            "networkcamera",
            "digitalsecuritycamera",
            "securitycamera",
            "ipcamera",
            "onvif",
        )
    ):
        device_type = "network_camera"
        capabilities.add("camera.video")
        capabilities.add("camera.upnp")
        if "onvif" in service_lower:
            capabilities.add("camera.onvif")

    return Observation(
        source=DiscoverySource.SSDP,
        names=names,
        ip_addresses={peer_ip},
        service_ids={root_usn} if root_usn else set(),
        vendor=vendor,
        device_type=device_type,
        capabilities=capabilities,
        services=[ServiceObservation(service_type=service_type, host=host)],
        metadata=headers,
    )


async def scan(timeout: float = 2.5) -> list[Observation]:
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setblocking(False)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    observations: list[Observation] = []
    seen: set[tuple[str, str, str]] = set()
    try:
        await loop.sock_sendto(sock, SSDP_REQUEST, SSDP_TARGET)
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                payload, peer = await asyncio.wait_for(loop.sock_recvfrom(sock, 65535), remaining)
            except TimeoutError:
                break
            observation = parse_packet(payload, peer[0])
            if observation is None:
                continue
            root_id = next(iter(observation.service_ids), "")
            service_type = observation.services[0].service_type
            identity = (peer[0], root_id, service_type)
            if identity not in seen:
                seen.add(identity)
                observations.append(observation)
    finally:
        sock.close()
    return observations
