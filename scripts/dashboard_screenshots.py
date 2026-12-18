"""Screenshot the dashboard with made-up sample devices.

Used by .github/workflows/dashboard-screenshots.yml. Two steps:

  python scripts/dashboard_screenshots.py serve --port 8765 [--src path/to/src]
  python scripts/dashboard_screenshots.py shoot --port 8765 --out shots/after [--views]

``serve`` starts the app on a throwaway data folder with discovery turned off and
a handful of sample devices, so no real network, devices or photos are involved.
``shoot`` opens it in headless Chromium at desktop and phone sizes.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

VIEWS = ("home", "controls", "lightning", "devices", "areas", "center", "activity")
VIEWPORTS = {"desktop": (1440, 900), "phone": (390, 844),
             "pi-7in-800x480": (800, 480), "pi-7in-720x1280": (720, 1280),
             "pi-7in-1280x720": (1280, 720)}

SAMPLE_DEVICES = [
    # (source, name, ip, mac, vendor, model, device_type, area)
    ("kasa", "Porch lights", "192.0.2.21", "02:00:00:00:00:21", "TP-Link", "KS200", "smart_switch", "Porch"),
    ("kasa", "Garage lights", "192.0.2.22", "02:00:00:00:00:22", "TP-Link", "KS200", "smart_switch", "Garage"),
    ("kasa", "Front door lamp", "192.0.2.23", "02:00:00:00:00:23", "TP-Link", "KP125M", "smart_plug", "Front door"),
    ("ssdp", "Living room TV", "192.0.2.31", "02:00:00:00:00:31", "Samsung", "QN65", "tv", "Living room"),
    ("ssdp", "Bonus room TV", "192.0.2.32", "02:00:00:00:00:32", "LG", "OLED55", "tv", "Upstairs"),
    ("mdns", "Kitchen speaker", "192.0.2.41", "02:00:00:00:00:41", "Sonos", "Era 100", "speaker", "Kitchen"),
    ("mdns", "Office printer", "192.0.2.42", "02:00:00:00:00:42", "Brother", "HL-L2350", "printer", None),
    ("neighbor", "Wi-Fi router", "192.0.2.1", "02:00:00:00:00:01", "Ubiquiti", "U6 Pro", "router", None),
    ("ble", "Garage sensor", None, None, "Govee", "H5075", "sensor", "Garage"),
]


def serve(port: int, src: str | None) -> None:
    data_dir = Path(tempfile.mkdtemp(prefix="dashboard-shots-"))
    os.environ.update({
        "IOT_DISCOVERY_DATA_DIR": str(data_dir),
        "IOT_DISCOVERY_AUTO_SCAN": "0",
        "IOT_DISCOVERY_KASA_METADATA_RECONCILE": "0",
        "IOT_DISCOVERY_LIVE_STATE_AUTO_REFRESH": "0",
        "IOT_DISCOVERY_FORD_SAMPLE": "1",
    })
    if src:
        sys.path.insert(0, str(Path(src).resolve()))

    import uvicorn
    from iot_discovery import app as app_module
    from iot_discovery.models import DiscoverySource, Observation

    async def seed() -> None:
        for source, name, ip, mac, vendor, model, kind, area in SAMPLE_DEVICES:
            observation = Observation(
                source=DiscoverySource(source),
                names={name},
                ip_addresses={ip} if ip else set(),
                mac_addresses={mac} if mac else set(),
                ble_addresses={"C2:00:00:00:00:51"} if source == "ble" else set(),
                vendor=vendor,
                model=model,
                device_type=kind,
            )
            device = await app_module.registry.ingest(observation)
            if area and hasattr(app_module.registry, "set_area"):
                await app_module.registry.set_area(device.id, area)

    asyncio.run(seed())
    print(f"serving {len(SAMPLE_DEVICES)} sample devices from {data_dir}", flush=True)
    uvicorn.run(app_module.app, host="127.0.0.1", port=port, log_level="warning")


def wait_for_server(base: str, timeout: float = 60) -> None:
    import urllib.request

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"dashboard did not start at {base}")


def shoot(port: int, out: Path, per_view: bool) -> None:
    from playwright.sync_api import sync_playwright

    base = f"http://127.0.0.1:{port}"
    wait_for_server(base)
    out.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for size_name, (width, height) in VIEWPORTS.items():
            for view in VIEWS if per_view else ("page",):
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    device_scale_factor=2,
                    color_scheme="dark",
                    is_mobile=size_name == "phone",
                    has_touch=size_name != "desktop",
                )
                if per_view:
                    context.add_init_script(f"localStorage.setItem('iot_dashboard_view', '{view}')")
                page = context.new_page()
                page.on("pageerror", lambda exc, v=view: errors.append(f"{size_name}/{v}: {exc}"))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                page.screenshot(path=str(out / f"{size_name}-{view}.png"), full_page=True)
                if per_view and view == "devices":
                    rows = page.locator("#deviceRows tr[data-id]")
                    if rows.count():
                        rows.first.click()
                        page.wait_for_timeout(1200)
                        page.screenshot(path=str(out / f"{size_name}-device-detail.png"))
                context.close()
        if per_view:
            context = browser.new_context(viewport={"width": 800, "height": 480}, has_touch=True, device_scale_factor=1, color_scheme="dark")
            page = context.new_page()
            page.on("pageerror", lambda exc: errors.append(f"pi-touch/{exc}"))
            response = page.goto(base + "/touch", wait_until="domcontentloaded")
            if response is None or not response.ok:
                raise RuntimeError("Dedicated Pi touchscreen route failed")
            page.get_by_role("button", name="Lightning").click()
            page.locator("#lightningPercent").filter(has_text="78%").wait_for(state="visible", timeout=15000)
            if page.evaluate("document.documentElement.scrollWidth > window.innerWidth"):
                raise RuntimeError("Pi touchscreen Lightning view overflows horizontally")
            page.screenshot(path=str(out / "pi-7in-800x480-touch-lightning.png"), full_page=True)
            context.close()
        browser.close()
    print(f"saved {len(list(out.glob('*.png')))} screenshots to {out}")
    if errors:
        print("page errors:\n" + "\n".join(errors))
        if per_view:
            raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    serve_args = sub.add_parser("serve")
    serve_args.add_argument("--port", type=int, default=8765)
    serve_args.add_argument("--src", help="load iot_discovery from this src folder instead")
    shoot_args = sub.add_parser("shoot")
    shoot_args.add_argument("--port", type=int, default=8765)
    shoot_args.add_argument("--out", type=Path, required=True)
    shoot_args.add_argument("--views", action="store_true", help="one screenshot per dashboard view")
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.port, args.src)
    else:
        shoot(args.port, args.out, args.views)


if __name__ == "__main__":
    main()
