from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Iterable

DEFAULT_OUI_PATH = Path("/usr/share/ieee-data/oui.txt")


def parse_oui_lines(lines: Iterable[str]) -> dict[str, str]:
    vendors: dict[str, str] = {}
    for line in lines:
        if "(base 16)" not in line:
            continue
        prefix, vendor = line.split("(base 16)", 1)
        key = "".join(char for char in prefix if char.isalnum()).upper()
        vendor = vendor.strip()
        if len(key) == 6 and vendor:
            vendors[key] = vendor
    return vendors


@lru_cache(maxsize=4)
def load_oui_database(path: str = str(DEFAULT_OUI_PATH)) -> dict[str, str]:
    source = Path(path)
    if not source.exists():
        return {}
    with source.open("r", encoding="utf-8", errors="replace") as handle:
        return parse_oui_lines(handle)


def vendor_for_mac(mac: str, path: str = str(DEFAULT_OUI_PATH)) -> str | None:
    normalized = "".join(char for char in mac if char.isalnum()).upper()
    if len(normalized) < 6:
        return None
    try:
        first_octet = int(normalized[:2], 16)
    except ValueError:
        return None
    if first_octet & 0x02:
        return None
    return load_oui_database(path).get(normalized[:6])
