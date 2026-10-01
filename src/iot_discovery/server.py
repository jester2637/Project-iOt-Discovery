from __future__ import annotations

import os
from pathlib import Path

import uvicorn
from pydantic import BaseModel


class ApplianceServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8080
    tls_enabled: bool = False
    certfile: str | None = None
    keyfile: str | None = None
    forwarded_allow_ips: str = "127.0.0.1"


def _port() -> int:
    raw = os.environ.get("IOT_DISCOVERY_PORT", "8080").strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError("IOT_DISCOVERY_PORT must be an integer.") from exc
    if not 1 <= value <= 65535:
        raise RuntimeError("IOT_DISCOVERY_PORT must be between 1 and 65535.")
    return value


def appliance_server_config() -> ApplianceServerConfig:
    certfile = os.environ.get("IOT_DISCOVERY_TLS_CERTFILE", "").strip() or None
    keyfile = os.environ.get("IOT_DISCOVERY_TLS_KEYFILE", "").strip() or None
    if bool(certfile) != bool(keyfile):
        raise RuntimeError("TLS configuration requires both IOT_DISCOVERY_TLS_CERTFILE and IOT_DISCOVERY_TLS_KEYFILE.")
    if certfile and keyfile:
        for label, value in (("certificate", certfile), ("private key", keyfile)):
            path = Path(value)
            if not path.is_file():
                raise RuntimeError(f"Configured TLS {label} file does not exist: {path}")
            if not os.access(path, os.R_OK):
                raise RuntimeError(f"Configured TLS {label} file is not readable: {path}")
    return ApplianceServerConfig(
        host=os.environ.get("IOT_DISCOVERY_HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_port(),
        tls_enabled=bool(certfile and keyfile),
        certfile=certfile,
        keyfile=keyfile,
        forwarded_allow_ips=os.environ.get("IOT_DISCOVERY_FORWARDED_ALLOW_IPS", "127.0.0.1").strip() or "127.0.0.1",
    )


def uvicorn_kwargs(config: ApplianceServerConfig) -> dict[str, object]:
    kwargs: dict[str, object] = {
        "host": config.host,
        "port": config.port,
        "proxy_headers": True,
        "forwarded_allow_ips": config.forwarded_allow_ips,
    }
    if config.tls_enabled:
        kwargs["ssl_certfile"] = config.certfile
        kwargs["ssl_keyfile"] = config.keyfile
    return kwargs


def main() -> None:
    config = appliance_server_config()
    from . import app as app_module
    from .dynamic_activation_runtime import install_dynamic_activation_runtime
    from .dynamic_authority_runtime import install_dynamic_authority_runtime
    from .dynamic_grant_bridge_runtime import install_dynamic_grant_bridge_runtime
    from .dynamic_quarantine_handoff_runtime import install_dynamic_quarantine_handoff_runtime
    from .dynamic_scoped_session_runtime import install_dynamic_scoped_session_runtime
    from .dynamic_scoped_grant_runtime import install_dynamic_scoped_grant_runtime
    from .dynamic_execution_admission_runtime import install_dynamic_execution_admission_runtime
    from .dynamic_provider_write_authorization_runtime import (
        install_dynamic_provider_write_authorization_runtime,
    )

    install_dynamic_activation_runtime(app_module)
    install_dynamic_authority_runtime(app_module)
    install_dynamic_grant_bridge_runtime(app_module)
    install_dynamic_quarantine_handoff_runtime(app_module)
    install_dynamic_scoped_session_runtime(app_module)
    install_dynamic_scoped_grant_runtime(app_module)
    install_dynamic_execution_admission_runtime(app_module)
    install_dynamic_provider_write_authorization_runtime(app_module)
    uvicorn.run(app_module.app, **uvicorn_kwargs(config))


if __name__ == "__main__":
    main()
