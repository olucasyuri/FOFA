"""FastAPI entrypoint for FOFA (local Uvicorn and Vercel Python Fluid Compute)."""

from __future__ import annotations

import hmac
import json
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import __version__
from app.auth import verify_access
from app.config import PROJECT_ROOT, get_settings
from app.llm import run_agent_turn
from app.mcp_server import handle_mcp_post
from app.storage import get_storage
from app.tools import build_default_registry

PUBLIC_DIR = PROJECT_ROOT / "public"
registry = build_default_registry()

app = FastAPI(title="FOFA Assistant", version=__version__)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_storage():
    return get_storage(get_settings())


class SessionCreateRequest(BaseModel):
    title: str = Field(default="Nova conversa", max_length=80)


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str = Field(..., min_length=1, max_length=8000)


class MuseWebhookRequest(BaseModel):
    sender: str = Field(..., min_length=1, max_length=120)
    text: str = Field(..., min_length=1, max_length=4000)
    session_id: str | None = None


@app.get("/api/health")
async def health() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "app": "fofa",
        "name": settings.assistant_name,
        "version": __version__,
        "mode": "vercel" if settings.is_vercel else "local",
        "storage": "supabase" if settings.supabase_configured else "sqlite",
    }


@app.get("/api/status", dependencies=[Depends(verify_access)])
async def status_endpoint() -> dict[str, Any]:
    settings = get_settings()
    storage = _get_storage()
    payload = settings.integration_status()
    payload["pending_actions_count"] = storage.count_pending_actions()
    payload["active_kael_requests_count"] = storage.count_active_kael_requests()
    payload["memory_count"] = storage.count_memories()
    payload["tools_count"] = len(registry.all_specs())
    return payload


@app.get("/api/sessions", dependencies=[Depends(verify_access)])
async def list_sessions() -> dict[str, Any]:
    storage = _get_storage()
    return {"sessions": storage.list_sessions(limit=40)}


@app.post("/api/sessions", dependencies=[Depends(verify_access)])
async def create_session(body: SessionCreateRequest) -> dict[str, Any]:
    storage = _get_storage()
    return storage.create_session(title=body.title)


@app.delete("/api/sessions/{session_id}", dependencies=[Depends(verify_access)])
async def delete_session(session_id: str) -> dict[str, Any]:
    storage = _get_storage()
    deleted = storage.delete_session(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    return {"deleted": True, "session_id": session_id}


@app.get("/api/sessions/{session_id}/messages", dependencies=[Depends(verify_access)])
async def get_session_messages(session_id: str) -> dict[str, Any]:
    storage = _get_storage()
    session = storage.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Sessão não encontrada.")
    return {
        "session": session,
        "messages": storage.list_messages(session_id, limit=200),
        "pending_actions": storage.list_pending_actions(session_id=session_id),
        "kael_requests": storage.list_kael_requests(session_id=session_id, limit=30),
    }


@app.post("/api/chat", dependencies=[Depends(verify_access)])
async def chat_endpoint(body: ChatRequest) -> dict[str, Any]:
    settings = get_settings()
    storage = _get_storage()
    clean_text = body.message.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Mensagem vazia.")

    title_hint = clean_text[:48] + ("..." if len(clean_text) > 48 else "")
    session = storage.ensure_session(body.session_id, title_hint=title_hint)
    if session["title"] == "Nova conversa":
        storage.update_session_title(session["id"], title_hint)

    storage.add_message(session["id"], "user", clean_text)

    turn = await run_agent_turn(
        session_id=session["id"],
        user_message=clean_text,
        settings=settings,
        storage=storage,
        registry=registry,
    )

    assistant_msg = storage.add_message(
        session["id"],
        "assistant",
        turn["reply"],
        tool_events=turn.get("tool_events") or [],
    )
    return {
        "session_id": session["id"],
        "message_id": assistant_msg["id"],
        "reply": turn["reply"],
        "tool_events": turn.get("tool_events") or [],
        "pending_actions": turn.get("pending_actions") or [],
        "kael_requests": turn.get("kael_requests") or [],
    }


@app.get("/api/actions/pending", dependencies=[Depends(verify_access)])
async def list_pending_actions(session_id: str | None = None) -> dict[str, Any]:
    storage = _get_storage()
    return {"actions": storage.list_pending_actions(session_id=session_id)}


@app.post("/api/actions/{action_id}/approve", dependencies=[Depends(verify_access)])
async def approve_action(action_id: str) -> dict[str, Any]:
    settings = get_settings()
    storage = _get_storage()
    action = storage.get_action(action_id)
    if not action:
        raise HTTPException(status_code=404, detail="Ação não encontrada.")
    if action["status"] != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Ação já finalizada com status '{action['status']}'.",
        )

    result = await registry.execute(
        name=action["tool_name"],
        arguments=action["arguments"],
        settings=settings,
        storage=storage,
    )
    final_status = "failed" if "error" in result else "approved"
    updated = storage.resolve_action(action_id, status=final_status, result=result)

    if final_status == "approved":
        note = f"Ação aprovada e executada: **{action['summary']}**.\n```json\n{json.dumps(result, ensure_ascii=False, indent=2)[:1500]}\n```"
    else:
        note = f"Ação aprovada, mas falhou: **{action['summary']}**.\nErro: `{result.get('error')}`"

    storage.add_message(
        action["session_id"],
        "assistant",
        note,
        tool_events=[{"tool": action["tool_name"], "status": final_status, "action_id": action_id}],
    )
    return {"action": updated, "result": result}


@app.post("/api/actions/{action_id}/reject", dependencies=[Depends(verify_access)])
async def reject_action(action_id: str) -> dict[str, Any]:
    storage = _get_storage()
    action = storage.get_action(action_id)
    if not action:
        raise HTTPException(status_code=404, detail="Ação não encontrada.")
    if action["status"] != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Ação já finalizada com status '{action['status']}'.",
        )

    updated = storage.resolve_action(action_id, status="rejected", result={"rejected_by_user": True})
    storage.add_message(
        action["session_id"],
        "assistant",
        f"Ação cancelada pelo usuário: **{action['summary']}**.",
        tool_events=[{"tool": action["tool_name"], "status": "rejected", "action_id": action_id}],
    )
    return {"action": updated}


@app.get("/api/memories", dependencies=[Depends(verify_access)])
async def list_memories(query: str = "") -> dict[str, Any]:
    storage = _get_storage()
    return {"memories": storage.search_memories(query=query, limit=100)}


@app.get("/api/kael/requests", dependencies=[Depends(verify_access)])
async def list_kael_requests_endpoint(
    session_id: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    storage = _get_storage()
    return {"requests": storage.list_kael_requests(session_id=session_id, status=status, limit=50)}


@app.get("/api/kael/requests/{request_id}", dependencies=[Depends(verify_access)])
async def get_kael_request_endpoint(request_id: str) -> dict[str, Any]:
    storage = _get_storage()
    req = storage.get_kael_request(request_id)
    if not req:
        raise HTTPException(status_code=404, detail="Pedido ao Kael não encontrado.")
    return {"request": req}


@app.delete("/api/memories/{memory_id}", dependencies=[Depends(verify_access)])
async def delete_memory(memory_id: str) -> dict[str, Any]:
    storage = _get_storage()
    deleted = storage.delete_memory(memory_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Memória não encontrada.")
    return {"deleted": True, "memory_id": memory_id}


@app.post("/api/integrations/muse/webhook")
async def muse_inbound_webhook(request: Request, body: MuseWebhookRequest) -> dict[str, Any]:
    """Inbound webhook endpoint ready for MUSE (WhatsApp Agent) in Phase 2."""
    settings = get_settings()
    expected_secret = settings.muse_webhook_secret
    if not expected_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MUSE_WEBHOOK_SECRET não está configurado no servidor.",
        )

    provided_secret = (request.headers.get("X-Muse-Secret") or "").strip()
    if not provided_secret or not hmac.compare_digest(provided_secret, expected_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Segredo X-Muse-Secret inválido ou ausente.",
        )

    storage = _get_storage()
    sender_key = body.sender.strip().replace(" ", "_")[:60]
    session_id = body.session_id or f"muse:{sender_key}"
    session = storage.ensure_session(session_id, title_hint=f"MUSE · {body.sender[:36]}")
    storage.add_message(session["id"], "user", body.text.strip())

    turn = await run_agent_turn(
        session_id=session["id"],
        user_message=body.text.strip(),
        settings=settings,
        storage=storage,
        registry=registry,
    )
    storage.add_message(
        session["id"],
        "assistant",
        turn["reply"],
        tool_events=turn.get("tool_events") or [],
    )
    return {
        "session_id": session["id"],
        "sender": body.sender,
        "reply": turn["reply"],
        "pending_actions": turn.get("pending_actions") or [],
    }


@app.post("/mcp")
async def mcp_post_endpoint(request: Request) -> Response:
    """Stateless MCP Streamable HTTP endpoint consumed by MUSE (Kael)."""
    return await handle_mcp_post(request, registry)


@app.get("/mcp")
async def mcp_get_endpoint() -> Response:
    return Response(status_code=status.HTTP_405_METHOD_NOT_ALLOWED, headers={"Allow": "POST"})


# Serve local PWA files via Uvicorn without crashing on Vercel if public/ is split onto CDN.
if PUBLIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(PUBLIC_DIR), html=True), name="public")
