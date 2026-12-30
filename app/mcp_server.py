"""Stateless MCP Streamable HTTP (JSON-RPC 2.0) server exposed at POST /mcp for MUSE (Kael)."""

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass
from typing import Any

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse

from app import __version__
from app.config import Settings, get_settings
from app.llm import run_agent_turn
from app.storage import get_storage
from app.tools import ToolRegistry

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
DEFAULT_PROTOCOL_VERSION = "2025-03-26"
MCP_SESSION_ID = "muse:kael"
MCP_SESSION_TITLE = "MUSE · Kael"


@dataclass(frozen=True)
class McpToolDef:
    name: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, Any]
    backend_tool: str | None = None
    queue_approval: bool = False
    builtin: str | None = None


def _ro(open_world: bool = False) -> dict[str, Any]:
    return {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": open_world}


def _rw(open_world: bool = False) -> dict[str, Any]:
    return {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": open_world}


MCP_TOOLS: tuple[McpToolDef, ...] = (
    # --- Read-only (13) ---
    McpToolDef(
        name="fofa_status",
        description="[SOMENTE LEITURA] Retorna o status da FOFA: ambiente, banco Supabase, modelo Gemini, integrações e contagens.",
        input_schema={"type": "object", "properties": {}},
        annotations=_ro(False),
        builtin="status",
    ),
    McpToolDef(
        name="fofa_memory_list",
        description="[SOMENTE LEITURA] Lista as memórias recentes salvas no Supabase da FOFA.",
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Máximo de memórias (1 a 100).", "default": 20}
            },
        },
        annotations=_ro(False),
        builtin="memory_list",
    ),
    McpToolDef(
        name="fofa_memory_search",
        description="[SOMENTE LEITURA] Pesquisa fatos e preferências na memória de longo prazo da FOFA no Supabase.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Termo de busca (vazio retorna as mais recentes)."}
            },
        },
        annotations=_ro(False),
        backend_tool="memory_search",
    ),
    McpToolDef(
        name="fofa_list_pending_actions",
        description="[SOMENTE LEITURA] Lista ações sensíveis aguardando aprovação humana no painel da FOFA.",
        input_schema={"type": "object", "properties": {}},
        annotations=_ro(False),
        builtin="list_pending",
    ),
    McpToolDef(
        name="fofa_github_list_repos",
        description="[SOMENTE LEITURA] Lista os repositórios mais recentes no GitHub.",
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Máximo de repositórios (1 a 30).", "default": 10}
            },
        },
        annotations=_ro(True),
        backend_tool="github_list_repos",
    ),
    McpToolDef(
        name="fofa_github_list_issues_prs",
        description="[SOMENTE LEITURA] Lista issues e pull requests de um repositório GitHub (owner/repo).",
        input_schema={
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repositório owner/repo (ou nome simples se houver default owner)."},
                "state": {"type": "string", "enum": ["open", "closed", "all"], "default": "open"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["repo"],
        },
        annotations=_ro(True),
        backend_tool="github_list_issues_prs",
    ),
    McpToolDef(
        name="fofa_github_recent_activity",
        description="[SOMENTE LEITURA] Consulta últimos commits e execuções de GitHub Actions de um repositório.",
        input_schema={
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repositório owner/repo."},
                "limit": {"type": "integer", "default": 5},
            },
            "required": ["repo"],
        },
        annotations=_ro(True),
        backend_tool="github_recent_activity",
    ),
    McpToolDef(
        name="fofa_vercel_list_projects",
        description="[SOMENTE LEITURA] Lista projetos da conta/time na Vercel.",
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 10}
            },
        },
        annotations=_ro(True),
        backend_tool="vercel_list_projects",
    ),
    McpToolDef(
        name="fofa_vercel_list_deployments",
        description="[SOMENTE LEITURA] Lista deployments recentes da Vercel com status, URL, branch e commit.",
        input_schema={
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Opcional: ID do projeto Vercel."},
                "limit": {"type": "integer", "default": 8},
            },
        },
        annotations=_ro(True),
        backend_tool="vercel_list_deployments",
    ),
    McpToolDef(
        name="fofa_vercel_get_deployment_logs",
        description="[SOMENTE LEITURA] Lê os últimos logs/eventos de build de um deployment específico na Vercel.",
        input_schema={
            "type": "object",
            "properties": {
                "deployment_id": {"type": "string", "description": "ID/UID do deployment na Vercel."},
                "limit": {"type": "integer", "default": 30},
            },
            "required": ["deployment_id"],
        },
        annotations=_ro(True),
        backend_tool="vercel_get_deployment_logs",
    ),
    McpToolDef(
        name="fofa_email_list_recent",
        description="[SOMENTE LEITURA] Lista os e-mails mais recentes da caixa de entrada via IMAP.",
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 8},
                "unread_only": {"type": "boolean", "default": False},
                "folder": {"type": "string", "default": "INBOX"},
            },
        },
        annotations=_ro(True),
        backend_tool="email_list_recent",
    ),
    McpToolDef(
        name="fofa_email_search",
        description="[SOMENTE LEITURA] Pesquisa e-mails via IMAP por assunto, remetente ou texto.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Termo de busca."},
                "limit": {"type": "integer", "default": 8},
                "folder": {"type": "string", "default": "INBOX"},
            },
            "required": ["query"],
        },
        annotations=_ro(True),
        backend_tool="email_search",
    ),
    McpToolDef(
        name="fofa_email_read_message",
        description="[SOMENTE LEITURA] Lê o conteúdo completo de um e-mail pelo UID IMAP.",
        input_schema={
            "type": "object",
            "properties": {
                "uid": {"type": "string", "description": "UID retornado por fofa_email_list_recent ou fofa_email_search."},
                "folder": {"type": "string", "default": "INBOX"},
            },
            "required": ["uid"],
        },
        annotations=_ro(True),
        backend_tool="email_read_message",
    ),
    # --- Internal writes / orchestration (2) ---
    McpToolDef(
        name="fofa_memory_save",
        description="[ESCRITA NA MEMÓRIA INTERNA] Salva um fato, preferência ou lembrete na memória persistente da FOFA no Supabase. Não altera serviços externos.",
        input_schema={
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "Informação a memorizar."},
                "category": {"type": "string", "description": "Categoria curta (ex.: preferencia, projeto, contato, rotina).", "default": "general"},
            },
            "required": ["content"],
        },
        annotations=_rw(False),
        backend_tool="memory_save",
    ),
    McpToolDef(
        name="fofa_chat",
        description="[CONVERSA / CONSULTA E FILA DE APROVAÇÃO] Envia uma mensagem à FOFA (Gemini + memória Supabase). Consultas rodam na hora; ações externas apenas entram na fila de aprovação humana.",
        input_schema={
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Mensagem ou instrução para a FOFA."},
                "session_id": {"type": "string", "description": "Opcional: ID da sessão (padrão: muse:kael)."},
            },
            "required": ["message"],
        },
        annotations=_rw(False),
        builtin="chat",
    ),
    # --- External action requests — QUEUED ONLY (3) ---
    McpToolDef(
        name="fofa_github_request_create_issue",
        description="[FILA DE APROVAÇÃO — NÃO EXECUTA SEM CONFIRMAÇÃO] Cria um pedido na fila de aprovação humana da FOFA para abrir uma issue no GitHub. Não cria a issue automaticamente.",
        input_schema={
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repositório owner/repo."},
                "title": {"type": "string", "description": "Título da issue."},
                "body": {"type": "string", "description": "Descrição detalhada da issue.", "default": ""},
            },
            "required": ["repo", "title"],
        },
        annotations=_rw(True),
        backend_tool="github_create_issue",
        queue_approval=True,
    ),
    McpToolDef(
        name="fofa_vercel_request_redeploy",
        description="[FILA DE APROVAÇÃO — NÃO EXECUTA SEM CONFIRMAÇÃO] Cria um pedido na fila de aprovação humana da FOFA para disparar redeploy na Vercel. Não executa o redeploy automaticamente.",
        input_schema={
            "type": "object",
            "properties": {
                "deployment_id": {"type": "string", "description": "ID do deployment base."},
                "name": {"type": "string", "description": "Nome do projeto na Vercel."},
                "target": {"type": "string", "enum": ["production", "preview"], "default": "production"},
            },
            "required": ["deployment_id", "name"],
        },
        annotations=_rw(True),
        backend_tool="vercel_redeploy",
        queue_approval=True,
    ),
    McpToolDef(
        name="fofa_email_request_send",
        description="[FILA DE APROVAÇÃO — NÃO EXECUTA SEM CONFIRMAÇÃO] Coloca um rascunho de e-mail na fila de aprovação humana da FOFA para envio via SMTP. Não envia automaticamente.",
        input_schema={
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "E-mail destinatário."},
                "subject": {"type": "string", "description": "Assunto do e-mail."},
                "body": {"type": "string", "description": "Corpo do e-mail em texto puro."},
            },
            "required": ["to", "subject", "body"],
        },
        annotations=_rw(True),
        backend_tool="email_send",
        queue_approval=True,
    ),
    # --- FOFA -> Kael (MUSE) asynchronous request relay (2) ---
    McpToolDef(
        name="fofa_kael_pending_requests",
        description=(
            "[ESCRITA INTERNA / FILA DE PEDIDOS] Busca pedidos pendentes enviados pela FOFA para o Kael "
            "processar (id, data/hora, tipo e conteúdo) e marca automaticamente como 'processing' "
            "para evitar processamento duplicado."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Máximo de pedidos a buscar (1 a 50).", "default": 10},
                "claim": {"type": "boolean", "description": "Se true, marca os pedidos como 'processing'.", "default": True},
                "reclaim_stale_minutes": {
                    "type": "integer",
                    "description": "Reabre pedidos presos em 'processing' há mais de X minutos (0 desativa).",
                    "default": 30,
                },
            },
        },
        annotations=_rw(False),
        builtin="kael_pending",
    ),
    McpToolDef(
        name="fofa_kael_submit_response",
        description=(
            "[ESCRITA INTERNA] Entrega a resposta do Kael para um pedido da FOFA (fecha o status para "
            "'responded' ou 'failed') e publica automaticamente a resposta na conversa do usuário na FOFA."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "ID do pedido retornado por fofa_kael_pending_requests."},
                "response": {"type": "string", "description": "Resposta final do Kael para exibir na FOFA."},
                "status": {
                    "type": "string",
                    "enum": ["responded", "failed"],
                    "description": "Status final do pedido.",
                    "default": "responded",
                },
            },
            "required": ["id", "response"],
        },
        annotations=_rw(False),
        builtin="kael_respond",
    ),
)

MCP_TOOL_MAP: dict[str, McpToolDef] = {tool.name: tool for tool in MCP_TOOLS}


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result})


def _jsonrpc_error(req_id: Any, code: int, message: str, http_status: int = 200) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
        status_code=http_status,
    )


def _tool_text_result(payload: Any, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(payload, ensure_ascii=False, indent=2),
            }
        ],
        "isError": is_error,
    }


def _verify_mcp_bearer(request: Request, settings: Settings) -> JSONResponse | None:
    if not settings.mcp_configured:
        return JSONResponse(
            {"error": "FOFA_MCP_TOKEN não está configurado no servidor."},
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    auth_header = (request.headers.get("Authorization") or "").strip()
    token = ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()

    if not token or not hmac.compare_digest(token, settings.mcp_token):
        return JSONResponse(
            {"error": "Token Bearer inválido ou ausente."},
            status_code=status.HTTP_401_UNAUTHORIZED,
            headers={"WWW-Authenticate": "Bearer"},
        )
    return None


async def _execute_mcp_tool(
    tool_def: McpToolDef,
    arguments: dict[str, Any],
    settings: Settings,
    registry: ToolRegistry,
) -> dict[str, Any]:
    storage = get_storage(settings)
    args = arguments if isinstance(arguments, dict) else {}

    if tool_def.queue_approval and tool_def.backend_tool:
        session = storage.ensure_session(MCP_SESSION_ID, title_hint=MCP_SESSION_TITLE)
        base_summary = registry.summarize_action(tool_def.backend_tool, args)
        summary = f"[Via MUSE/Kael] {base_summary}"
        action = storage.create_pending_action(
            session_id=session["id"],
            tool_name=tool_def.backend_tool,
            arguments=args,
            summary=summary,
        )
        storage.add_message(
            session["id"],
            "assistant",
            f"Solicitação recebida via MUSE/Kael e enviada para aprovação: **{summary}** (id=`{action['id']}`).",
            tool_events=[{"tool": tool_def.backend_tool, "status": "awaiting_approval", "action_id": action["id"]}],
        )
        return _tool_text_result(
            {
                "status": "awaiting_user_approval",
                "action_id": action["id"],
                "summary": summary,
                "message": "Ação colocada na fila de aprovação humana da FOFA. Ela NÃO foi executada ainda; aprove no painel web da FOFA.",
            }
        )

    if tool_def.builtin == "status":
        payload = settings.integration_status()
        payload["pending_actions_count"] = storage.count_pending_actions()
        payload["memory_count"] = storage.count_memories()
        payload["mcp_tools_count"] = len(MCP_TOOLS)
        return _tool_text_result(payload)

    if tool_def.builtin == "memory_list":
        limit = max(1, min(int(args.get("limit") or 20), 100))
        items = storage.list_memories(limit=limit)
        return _tool_text_result({"count": len(items), "memories": items})

    if tool_def.builtin == "list_pending":
        actions = storage.list_pending_actions()
        return _tool_text_result({"count": len(actions), "actions": actions})

    if tool_def.builtin == "kael_pending":
        limit = max(1, min(int(args.get("limit") or 10), 50))
        claim = bool(args.get("claim", True))
        reclaim_stale = int(args.get("reclaim_stale_minutes", 30))
        items = storage.claim_pending_kael_requests(
            limit=limit,
            claim=claim,
            reclaim_stale_minutes=reclaim_stale,
        )
        return _tool_text_result({"count": len(items), "requests": items})

    if tool_def.builtin == "kael_respond":
        req_id = str(args.get("id") or "").strip()
        response_text = str(args.get("response") or "").strip()
        final_status = str(args.get("status") or "responded").strip().lower()
        if final_status not in {"responded", "failed"}:
            final_status = "responded"
        if not req_id or not response_text:
            return _tool_text_result(
                {"error": "Os campos 'id' e 'response' são obrigatórios."},
                is_error=True,
            )
        updated = storage.submit_kael_response(req_id, response_text, status=final_status)
        if not updated:
            return _tool_text_result(
                {"error": f"Pedido '{req_id}' não encontrado."},
                is_error=True,
            )
        label = "Resposta do Kael (MUSE)" if final_status == "responded" else "Falha reportada pelo Kael (MUSE)"
        storage.add_message(
            updated["session_id"],
            "assistant",
            f"**{label}:**\n\n{response_text}",
            tool_events=[
                {"tool": "kael_response", "status": final_status, "request_id": updated["id"]}
            ],
        )
        return _tool_text_result({"saved": True, "request": updated})

    if tool_def.builtin == "chat":
        message = str(args.get("message") or "").strip()
        if not message:
            return _tool_text_result({"error": "O campo 'message' é obrigatório."}, is_error=True)
        sid = str(args.get("session_id") or MCP_SESSION_ID).strip()[:80] or MCP_SESSION_ID
        session = storage.ensure_session(sid, title_hint=MCP_SESSION_TITLE)
        storage.add_message(session["id"], "user", message)
        turn = await run_agent_turn(
            session_id=session["id"],
            user_message=message,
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
        return _tool_text_result(
            {
                "session_id": session["id"],
                "reply": turn["reply"],
                "tool_events": turn.get("tool_events") or [],
                "pending_actions": turn.get("pending_actions") or [],
            }
        )

    if tool_def.backend_tool:
        result = await registry.execute(tool_def.backend_tool, args, settings, storage)
        return _tool_text_result(result, is_error="error" in result)

    return _tool_text_result({"error": f"Ferramenta sem manipulador: {tool_def.name}"}, is_error=True)


async def handle_mcp_post(request: Request, registry: ToolRegistry) -> Response:
    settings = get_settings()
    auth_error = _verify_mcp_bearer(request, settings)
    if auth_error is not None:
        return auth_error

    try:
        body = await request.json()
    except Exception:
        return _jsonrpc_error(None, -32700, "JSON inválido.", http_status=status.HTTP_400_BAD_REQUEST)

    if not isinstance(body, dict):
        return _jsonrpc_error(None, -32600, "Requisição JSON-RPC inválida.", http_status=status.HTTP_400_BAD_REQUEST)

    method = body.get("method")
    req_id = body.get("id")
    params = body.get("params") or {}

    if not isinstance(method, str) or not method:
        return _jsonrpc_error(req_id, -32600, "Campo 'method' ausente ou inválido.")

    # Notifications (no id field) receive HTTP 202 Accepted with empty body.
    if "id" not in body or method == "notifications/initialized":
        return Response(status_code=status.HTTP_202_ACCEPTED)

    if method == "initialize":
        requested = str(params.get("protocolVersion") or "").strip()
        negotiated = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fofa-mcp", "version": __version__},
                "instructions": (
                    "Servidor MCP stateless da FOFA. Ferramentas com prefixo [SOMENTE LEITURA] não alteram nada; "
                    "ferramentas [FILA DE APROVAÇÃO] apenas criam pedidos pendentes para confirmação humana no painel da FOFA."
                ),
            },
        )

    if method == "ping":
        return _jsonrpc_result(req_id, {})

    if method == "tools/list":
        tools_payload = [
            {
                "name": t.name,
                "description": t.description,
                "inputSchema": t.input_schema,
                "annotations": t.annotations,
            }
            for t in MCP_TOOLS
        ]
        return _jsonrpc_result(req_id, {"tools": tools_payload})

    if method == "tools/call":
        tool_name = str(params.get("name") or "").strip()
        tool_def = MCP_TOOL_MAP.get(tool_name)
        if not tool_def:
            return _jsonrpc_error(req_id, -32602, f"Ferramenta MCP desconhecida: {tool_name}")
        arguments = params.get("arguments") or {}
        try:
            call_result = await _execute_mcp_tool(tool_def, arguments, settings, registry)
            return _jsonrpc_result(req_id, call_result)
        except Exception as exc:
            return _jsonrpc_result(req_id, _tool_text_result({"error": str(exc)}, is_error=True))

    return _jsonrpc_error(req_id, -32601, f"Método não suportado: {method}")
