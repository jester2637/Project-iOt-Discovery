#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ipaddress
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path


def sanitized_hostname(value: str) -> str:
    host = value.strip().rstrip(".")
    if not host or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-." for ch in host):
        raise ValueError("Hostname contains unsupported characters.")
    return host


def san_entries(hostname: str, ip_values: list[str]) -> list[str]:
    host = sanitized_hostname(hostname)
    entries = [f"DNS:{host}"]
    local_name = host if host.lower().endswith(".local") else f"{host}.local"
    if local_name.lower() != host.lower():
        entries.append(f"DNS:{local_name}")
    for raw in ip_values:
        entries.append(f"IP:{ipaddress.ip_address(raw.strip())}")
    return entries


def run_checked(args: list[str]) -> None:
    subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def generate(output_dir: Path, hostname: str, ip_values: list[str]) -> dict[str, Path]:
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("OpenSSL is required to generate local TLS certificates.")
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(output_dir, 0o700)
    paths = {
        "ca_key": output_dir / "local-ca.key",
        "ca_cert": output_dir / "local-ca.crt",
        "server_key": output_dir / "server.key",
        "server_cert": output_dir / "server.crt",
    }
    existing = [path for path in paths.values() if path.exists()]
    if existing:
        raise RuntimeError("Refusing to overwrite existing TLS material: " + ", ".join(str(path) for path in existing))

    sans = san_entries(hostname, ip_values)
    with tempfile.TemporaryDirectory(prefix="iot-tls-") as temporary:
        temp = Path(temporary)
        csr = temp / "server.csr"
        ext = temp / "server.ext"
        serial = temp / "ca.srl"
        ext.write_text(
            "basicConstraints=critical,CA:FALSE\n"
            "keyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\n"
            f"subjectAltName={','.join(sans)}\n",
            encoding="utf-8",
        )
        run_checked([
            openssl, "req", "-x509", "-newkey", "rsa:3072", "-sha256", "-nodes",
            "-keyout", str(paths["ca_key"]), "-out", str(paths["ca_cert"]),
            "-days", "3650", "-subj", "/CN=Project iOt Discovery Local CA",
            "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        ])
        run_checked([
            openssl, "req", "-new", "-newkey", "rsa:3072", "-sha256", "-nodes",
            "-keyout", str(paths["server_key"]), "-out", str(csr),
            "-subj", f"/CN={sanitized_hostname(hostname)}",
        ])
        run_checked([
            openssl, "x509", "-req", "-in", str(csr),
            "-CA", str(paths["ca_cert"]), "-CAkey", str(paths["ca_key"]),
            "-CAserial", str(serial), "-CAcreateserial", "-out", str(paths["server_cert"]),
            "-days", "365", "-sha256", "-extfile", str(ext),
        ])
    if os.name != "nt":
        os.chmod(paths["ca_key"], 0o600)
        os.chmod(paths["server_key"], 0o600)
        os.chmod(paths["ca_cert"], 0o644)
        os.chmod(paths["server_cert"], 0o644)
    return paths


def fingerprint(cert_path: Path) -> str:
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError("OpenSSL is required to inspect the local CA certificate.")
    result = subprocess.run(
        [openssl, "x509", "-in", str(cert_path), "-noout", "-fingerprint", "-sha256"],
        check=True, capture_output=True, text=True,
    )
    return result.stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate local TLS material for Project iOt Discovery.")
    parser.add_argument("--output-dir", default="data/tls")
    parser.add_argument("--hostname", default=socket.gethostname())
    parser.add_argument("--ip", action="append", default=[], dest="ips")
    args = parser.parse_args()
    paths = generate(Path(args.output_dir), args.hostname, args.ips)
    print(f"Local CA certificate: {paths['ca_cert']}")
    print(f"Server certificate: {paths['server_cert']}")
    print(f"Server private key: {paths['server_key']}")
    print(f"CA private key: {paths['ca_key']} (keep private)")
    print(fingerprint(paths["ca_cert"]))
    print("Trust local-ca.crt on each operator device before enabling appliance TLS.")


if __name__ == "__main__":
    main()
