from __future__ import annotations

import hmac
import os

from pydantic import BaseModel


class AuthDecision(BaseModel):
    scope: str
    allowed: bool
    configured: bool
    reason: str


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def authorize(scope: str, authorization: str | None) -> AuthDecision:
    env_name = {
        "admin": "IOT_DISCOVERY_ADMIN_TOKEN",
        "control": "IOT_DISCOVERY_CONTROL_TOKEN",
    }.get(scope)
    if env_name is None:
        raise ValueError(f"Unknown authorization scope: {scope}")
    secret = os.environ.get(env_name, "").strip()
    if not secret:
        return AuthDecision(
            scope=scope,
            allowed=False,
            configured=False,
            reason=f"{scope.capitalize()} mutations are disabled because no token is configured.",
        )

    provided = _bearer_token(authorization)
    if provided is None:
        return AuthDecision(
            scope=scope,
            allowed=False,
            configured=True,
            reason=f"A valid Bearer token is required for {scope} mutations.",
        )

    allowed = hmac.compare_digest(provided, secret)
    return AuthDecision(
        scope=scope,
        allowed=allowed,
        configured=True,
        reason=(
            f"{scope.capitalize()} authorization accepted."
            if allowed
            else f"Bearer token is not authorized for {scope} mutations."
        ),
    )
