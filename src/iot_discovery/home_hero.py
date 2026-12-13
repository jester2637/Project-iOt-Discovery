"""Optional local photo for the dashboard's Home hero.

The photo and its hotspot layout live in ``<data dir>/home/`` so they stay out of
git and are served only by this appliance. Without a photo the dashboard keeps
its built-in illustration.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

PHOTO_NAMES = ("hero.jpg", "hero.jpeg", "hero.png", "hero.webp")
LAYOUT_NAME = "hero.json"
MAX_HOTSPOTS = 12
MAX_LAYOUT_BYTES = 64 * 1024

# Anchor points, in percent of the photo's width and height, for a front view of
# a house with a covered porch on the left, the front door beside it, a single
# wide garage door on the right and an upstairs gable window above the garage.
# Override them with hero.json when the photo is framed differently.
DEFAULT_HOTSPOTS: tuple[dict[str, Any], ...] = (
    {"id": "porch", "label": "Porch", "x": 25.5, "y": 62.5, "area": "Porch"},
    {"id": "front-door", "label": "Front door", "x": 39.8, "y": 66.0, "area": "Front door"},
    {"id": "garage", "label": "Garage", "x": 59.0, "y": 61.0, "area": "Garage"},
    {"id": "upstairs", "label": "Upstairs", "x": 58.4, "y": 39.5, "area": "Upstairs"},
    {"id": "dormers", "label": "Dormers", "x": 28.5, "y": 43.0, "area": "Dormers"},
)


def home_dir(data_dir: Path) -> Path:
    return data_dir / "home"


def find_photo(data_dir: Path) -> Path | None:
    folder = home_dir(data_dir)
    for name in PHOTO_NAMES:
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return None


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())[:limit]
    return cleaned or None


def _percent(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return round(min(max(number, 0.0), 100.0), 2)


def clean_hotspots(raw: Any) -> list[dict[str, Any]]:
    """Keep well-formed hotspots only, with bounded text and 0-100 positions."""
    if not isinstance(raw, list):
        return []
    hotspots: list[dict[str, Any]] = []
    for index, item in enumerate(raw[:MAX_HOTSPOTS]):
        if not isinstance(item, dict):
            continue
        label = _text(item.get("label"), 40)
        x = _percent(item.get("x"))
        y = _percent(item.get("y"))
        if label is None or x is None or y is None:
            continue
        spot: dict[str, Any] = {
            "id": _text(item.get("id"), 40) or f"spot-{index + 1}",
            "label": label,
            "x": x,
            "y": y,
        }
        area = _text(item.get("area"), 80)
        device_id = _text(item.get("device_id"), 200)
        if area:
            spot["area"] = area
        if device_id:
            spot["device_id"] = device_id
        hotspots.append(spot)
    return hotspots


def load_layout(data_dir: Path) -> tuple[list[dict[str, Any]], str | None]:
    """Return the hotspots and an error note when hero.json can't be used."""
    path = home_dir(data_dir) / LAYOUT_NAME
    if not path.is_file():
        return [dict(spot) for spot in DEFAULT_HOTSPOTS], None
    try:
        if path.stat().st_size > MAX_LAYOUT_BYTES:
            raise ValueError("hero.json is larger than 64 KB")
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [dict(spot) for spot in DEFAULT_HOTSPOTS], f"hero.json ignored: {type(exc).__name__}"
    raw = payload.get("hotspots") if isinstance(payload, dict) else payload
    hotspots = clean_hotspots(raw)
    if not hotspots:
        return [dict(spot) for spot in DEFAULT_HOTSPOTS], "hero.json ignored: no usable hotspots"
    return hotspots, None


def home_hero_config(data_dir: Path) -> dict[str, Any]:
    photo = find_photo(data_dir)
    hotspots, note = load_layout(data_dir)
    config: dict[str, Any] = {
        "photo": photo is not None,
        "photo_url": f"/home/photo?v={int(photo.stat().st_mtime)}" if photo else None,
        "hotspots": hotspots if photo else [],
    }
    if note and photo:
        config["note"] = note
    return config
