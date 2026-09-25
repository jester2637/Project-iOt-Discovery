#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iot_discovery.operator_sessions import (  # noqa: E402
    current_operator_session_policy,
    pairing_file_path,
    token_digest,
)


def main() -> None:
    policy = current_operator_session_policy()
    if not policy.enabled:
        raise SystemExit("Operator sessions are disabled. Enable them before generating a pairing ticket.")
    path = pairing_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(24)
    now = time.time()
    payload = {
        "version": 1,
        "token_digest": token_digest(token),
        "created_at": now,
        "expires_at": now + policy.pairing_ttl_seconds,
    }
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    os.chmod(temp, 0o600)
    temp.replace(path)
    print("One-time operator pairing token (expires in %ss):" % policy.pairing_ttl_seconds)
    print(token)
    print("The token is stored only as a digest on disk and is consumed after one successful pairing.")
    print("Non-loopback pairing requires HTTPS.")


if __name__ == "__main__":
    main()
