from __future__ import annotations

import json
import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


_bearer = HTTPBearer(auto_error=True)


@dataclass(frozen=True)
class AuthenticatedIdentity:
    subject: str
    roles: frozenset[str]


def get_authenticated_identity(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
) -> AuthenticatedIdentity:
    if os.getenv("APP_CAD_AUTH_ENABLED", "true").strip().lower() not in {
        "1",
        "true",
        "yes",
    }:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not enabled",
        )

    raw_tokens = os.getenv("APP_CAD_AUTH_TOKENS", "").strip()
    if not raw_tokens:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication configuration is missing",
        )

    try:
        token_config = json.loads(raw_tokens)
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication configuration is invalid",
        ) from error

    configured = token_config.get(credentials.credentials)
    if not isinstance(configured, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
        )

    subject = configured.get("subject")
    roles = configured.get("roles")
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authenticated subject is invalid",
        )
    if not isinstance(roles, list) or not all(
        isinstance(role, str) for role in roles
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authenticated roles are invalid",
        )
    return AuthenticatedIdentity(
        subject=subject.strip(),
        roles=frozenset(roles),
    )


def require_roles(*required_roles: str):
    def dependency(
        identity: AuthenticatedIdentity = Depends(
            get_authenticated_identity
        ),
    ) -> AuthenticatedIdentity:
        if not set(required_roles).intersection(identity.roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The authenticated identity lacks required role",
            )
        return identity

    return dependency
