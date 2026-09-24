from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
from typing import Any

from ..models import DiscoverySource, Observation
from ..oui import vendor_for_mac


USABLE_STATES = {"REACHABLE", "STALE", "DELAY", "PROBE", "PERMANENT", "NOARP"}


def parse_entries(entries: list[dict[str, Any]]) -> list[Observation]:
    observations: list[Observation] = []
    for entry in entries:
        ip = entry.get("dst")
        mac = entry.get("lladdr")
        raw_state = entry.get("state", [])
        if isinstance(raw_state, list):
            states = {str(value).upper() for value in raw_state}
        else:
            states = {str(raw_state).upper()}
        state = next((value for value in USABLE_STATES if value in states), None)
        if not ip or not mac or state is None:
            continue
        observations.append(
            Observation(
                source=DiscoverySource.NEIGHBOR,
                ip_addresses={ip},
                mac_addresses={mac},
                vendor=vendor_for_mac(mac),
                metadata={"interface": entry.get("dev"), "state": state},
            )
        )
    return observations


async def _local_ipv4_networks() -> list[tuple[ipaddress.IPv4Network, str]]:
    process = await asyncio.create_subprocess_exec(
        "ip", "-j", "addr", "show",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, _ = await process.communicate()
    if process.returncode != 0:
        return []

    interfaces = json.loads(stdout.decode() or "[]")
    networks: list[tuple[ipaddress.IPv4Network, str]] = []
    for interface in interfaces:
        if interface.get("ifname") == "lo" or interface.get("operstate") == "DOWN":
            continue
        for address in interface.get("addr_info", []):
            if address.get("family") != "inet" or address.get("scope") != "global":
                continue
            local = address.get("local")
            prefixlen = address.get("prefixlen")
            if local is None or prefixlen is None:
                continue
            network = ipaddress.ip_network(f"{local}/{prefixlen}", strict=False)
            if network.num_addresses <= 1024:
                networks.append((network, local))
    return networks


async def _prime_neighbor_cache(settle_seconds: float = 0.8) -> None:
    networks = await _local_ipv4_networks()
    if not networks:
        return

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        for network, local in networks:
            for host in network.hosts():
                host_text = str(host)
                if host_text == local:
                    continue
                try:
                    sock.sendto(b"\x00", (host_text, 9))
                except OSError:
                    continue
    finally:
        sock.close()

    await asyncio.sleep(settle_seconds)


async def scan(active: bool = True) -> list[Observation]:
    if active:
        await _prime_neighbor_cache()

    process = await asyncio.create_subprocess_exec(
        "ip", "-j", "neigh", "show",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        message = stderr.decode(errors="replace").strip()
        raise RuntimeError(f"ip neigh failed: {message}")
    payload = json.loads(stdout.decode() or "[]")
    return parse_entries(payload)
