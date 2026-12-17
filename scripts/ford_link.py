"""Link a Ford F-150 Lightning to the dashboard (one time, read-only access).

Run it on the Pi from the project folder, as the user the service runs as:

    cd /home/iotuser/project-iot-discovery
    .venv/bin/python scripts/ford_link.py

It asks for your Ford developer app's Client ID and Secret (once), prints a Ford
sign-in address, and waits for you to paste back the address your browser
lands on after you approve access. The page at that address won't load; that is
expected, only the address matters. Tokens go to data/ford/tokens.json (owner
read-only, git-ignored). The dashboard picks them up within a minute.

    --status      show whether credentials and tokens are present (no network)
    --forget      delete the saved tokens (unlinks the truck from the dashboard)
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from iot_discovery.ford_lightning import (  # noqa: E402
    CREDENTIALS_NAME,
    DEFAULT_REDIRECT_URI,
    forget_tokens,
    FordApiError,
    FordAuthError,
    FordClient,
    FordRateLimited,
    authorize_url,
    headline,
    code_from_redirect,
    ford_dir,
    load_config,
    load_tokens,
    normalize_telemetry,
    vehicle_from_garage,
    write_private_json,
)


def data_dir() -> Path:
    return Path(os.environ.get("IOT_DISCOVERY_DATA_DIR", "data")).resolve()


def ask_credentials(folder: Path) -> None:
    print("Enter your Ford developer app details (from developer.ford.com).")
    client_id = input("Client ID: ").strip()
    client_secret = getpass.getpass("Client Secret (hidden): ").strip()
    redirect = input(f"Redirect URL registered on the app [{DEFAULT_REDIRECT_URI}]: ").strip() or DEFAULT_REDIRECT_URI
    if not client_id or not client_secret:
        raise SystemExit("Client ID and Secret are both needed.")
    write_private_json(folder / CREDENTIALS_NAME, {
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect,
    })
    print(f"Saved to {folder / CREDENTIALS_NAME} (readable only by you).\n")


async def link(base: Path) -> None:
    config = load_config(base)
    if not config.configured:
        ask_credentials(ford_dir(base))
        config = load_config(base)
    state = secrets.token_urlsafe(16)
    print("1. Open this address in a browser and sign in with the Ford account your truck is on:\n")
    print(authorize_url(config, state))
    print("\n2. Pick the truck and approve read access.")
    print(f"3. Your browser then goes to {config.redirect_uri}?code=... and shows an error page.")
    print("   That's expected. Copy the whole address from the address bar and paste it here.")
    print("   Do it within a few minutes: the code in it expires quickly.\n")
    redirected = input("Address: ").strip()
    code = code_from_redirect(redirected, state)
    client = FordClient(config, base)
    await client.exchange_code(code)
    print("\nLinked. Tokens saved. Checking that Ford answers...")
    try:
        info = vehicle_from_garage(await client.garage())
        vehicle = normalize_telemetry(await client.telemetry())
    except FordRateLimited:
        print("Ford asked us to slow down; the dashboard will retry on its own schedule.")
        return
    except FordApiError as exc:
        print(f"Linked, but the first data read failed ({exc}). The dashboard will keep trying.")
        return
    name = " ".join(part for part in [(info or {}).get("year"), (info or {}).get("model")] if part) or "Vehicle"
    print(f"{name} (VIN ending {vehicle.get('vin_suffix') or '????'}): {headline(vehicle)}")
    print(f"Ford reported {len(vehicle['metric_names'])} metrics. The dashboard will show it within a minute.")


def status(base: Path) -> None:
    config = load_config(base)
    tokens = load_tokens(base)
    print(f"Credentials: {'set (' + config.source + ')' if config.configured else 'missing'}")
    print(f"Redirect URL: {config.redirect_uri}")
    print(f"Tokens: {'saved' if tokens else 'not linked'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true")
    group.add_argument("--forget", action="store_true")
    args = parser.parse_args()
    base = data_dir()
    if args.status:
        status(base)
        return
    if args.forget:
        forget_tokens(base)
        print("Local tokens deleted. The dashboard will show the truck as not linked. "
              "Revoke access in Ford's account settings too if you want to withdraw Ford-side consent.")
        return
    try:
        asyncio.run(link(base))
    except FordAuthError as exc:
        raise SystemExit(f"Not linked: {exc}")
    except FordRateLimited:
        raise SystemExit("Ford asked us to slow down. Wait a few minutes and run this again.")
    except FordApiError as exc:
        raise SystemExit(f"Not linked: {exc}")
    except KeyboardInterrupt:
        raise SystemExit("\nCancelled.")


if __name__ == "__main__":
    main()
