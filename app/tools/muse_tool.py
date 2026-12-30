"""MUSE (WhatsApp Agent) connector tools — Phase 2 webhook bridge."""

from __future__ import annotations

from typing import Any

import httpx

from app.config import Settings

TIMEOUT_SECONDS = 10.0


async def muse_status(settings: Settings) -> dict[str, Any]:
    configured = settings.muse_configured
    result: dict[str, Any] = {
        "configured": configured,
        "inbound_webhook_ready": bool(settings.muse_webhook_secret),
        "inbound_endpoint": "/api/integrations/muse/webhook",
    }
    if not configured:
        result["hint"] = (
            "Defina MUSE_WEBHOOK_URL, MUSE_API_KEY (opcional) e MUSE_WEBHOOK_SECRET "
            "para conectar seu agente MUSE do WhatsApp."
        )
        return result

    headers: dict[str, str] = {}
    if settings.muse_api_key:
        headers["Authorization"] = f"Bearer {settings.muse_api_key}"

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.head(settings.muse_webhook_url, headers=headers)
        result["reachable"] = resp.status_code < 500
        result["http_status"] = resp.status_code
    except Exception as exc:
        result["reachable"] = False
        result["detail"] = str(exc)[:200]
    return result


async def muse_send_message(
    settings: Settings,
    recipient: str,
    message: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not settings.muse_configured:
        return {
            "error": "MUSE não configurado.",
            "hint": "Defina MUSE_WEBHOOK_URL no .env ou na Vercel antes de enviar mensagens pelo WhatsApp.",
        }

    clean_recipient = (recipient or "").strip()
    clean_message = (message or "").strip()
    if not clean_recipient or not clean_message:
        return {"error": "Campos 'recipient' e 'message' são obrigatórios."}

    headers = {"Content-Type": "application/json"}
    if settings.muse_api_key:
        headers["Authorization"] = f"Bearer {settings.muse_api_key}"

    payload: dict[str, Any] = {
        "source": "fofa",
        "recipient": clean_recipient,
        "message": clean_message,
        "metadata": metadata or {},
    }

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.post(settings.muse_webhook_url, headers=headers, json=payload)
    if resp.status_code >= 400:
        return {"error": f"MUSE webhook ({resp.status_code})", "detail": resp.text[:400]}

    try:
        body = resp.json()
    except ValueError:
        body = resp.text[:400]
    return {"sent": True, "recipient": clean_recipient, "response": body}
