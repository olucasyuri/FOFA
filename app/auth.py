"""Optional access-key authentication for protecting cloud deployments."""

from __future__ import annotations

import hmac

from fastapi import HTTPException, Request, status

from app.config import get_settings


def _extract_candidate_key(request: Request) -> str:
    fofa_key = (request.headers.get("X-Fofa-Key") or "").strip()
    if fofa_key:
        return fofa_key

    legacy_key = (request.headers.get("X-Jarvis-Key") or "").strip()
    if legacy_key:
        return legacy_key

    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()

    return ""


async def verify_access(request: Request) -> None:
    """Allow all requests when FOFA_ACCESS_KEY is unset; enforce constant-time check otherwise."""
    settings = get_settings()
    expected = settings.access_key
    if not expected:
        return

    provided = _extract_candidate_key(request)
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Chave de acesso inválida ou ausente.",
        )
