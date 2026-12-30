"""FOFA -> Kael (MUSE) asynchronous request relay tool."""

from __future__ import annotations

from typing import Any

VALID_REQUEST_TYPES = {
    "consulta",
    "relatorio",
    "whatsapp",
    "email",
    "github",
    "vercel",
    "geral",
}


async def ask_kael(
    storage: Any,
    session_id: str,
    content: str,
    request_type: str = "consulta",
) -> dict[str, Any]:
    clean_content = (content or "").strip()
    if not clean_content:
        return {"error": "Descreva o pedido que deseja enviar ao Kael."}
    if not session_id:
        return {"error": "Sessão ativa ausente para registrar o pedido ao Kael."}

    req_type = (request_type or "consulta").strip().lower()
    if req_type not in VALID_REQUEST_TYPES:
        req_type = "geral"

    record = storage.create_kael_request(
        session_id=session_id,
        content=clean_content,
        request_type=req_type,
    )
    return {
        "queued": True,
        "request": record,
        "message": (
            f"Pedido registrado na fila do Kael (id={record['id']}, tipo={req_type}). "
            "Assim que a rotina agendada do Kael buscar o pedido e responder, "
            "a resposta aparecerá automaticamente nesta conversa."
        ),
    }
