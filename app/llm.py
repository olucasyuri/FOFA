"""LLM orchestrator with tool-calling loop, approval interception, and diagnostic mode."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import httpx

from app.config import Settings
from app.storage import Storage
from app.tools import ToolRegistry

MAX_TOOL_ROUNDS = 6
LLM_TIMEOUT_SECONDS = 45.0

OPENAI_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}


def build_system_prompt(settings: Settings, storage: Storage) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    status = settings.integration_status()
    memories = storage.list_memories(limit=15)

    integrations_lines = [
        f"- Ambiente: {status['environment']}",
        f"- Banco de dados: {status['storage']['backend']}",
        f"- GitHub: {'conectado' if status['github']['configured'] else 'não configurado'}",
        f"- Vercel: {'conectado' if status['vercel']['configured'] else 'não configurado'}",
        f"- E-mail (IMAP/SMTP): {'conectado' if status['email']['configured'] else 'não configurado'}",
        f"- MUSE (WhatsApp): {'conectado' if status['muse']['configured'] else 'não configurado (Fase 2)'}",
    ]

    memory_block = ""
    if memories:
        formatted = "\n".join(f"- [{m['category']}] {m['content']}" for m in memories)
        memory_block = f"\n\nMemórias recentes do usuário:\n{formatted}"

    return (
        f"Você é a {settings.assistant_name}, uma assistente pessoal inteligente (no estilo JARVIS) em português do Brasil.\n"
        f"Data/hora atual: {now_str}.\n"
        "Identidade e estilo: voz e persona feminina, acolhedora, objetiva, esperta e proativa. "
        "Fale naturalmente no feminino ('Estou pronta', 'Encontrei', 'Deixei aguardando sua confirmação'), "
        "sem usar o tom formal masculino 'senhor'.\n"
        "Regras importantes:\n"
        "1. Use as ferramentas disponíveis sempre que precisar consultar GitHub, Vercel, e-mails, memórias ou MUSE.\n"
        "2. Você tem a ferramenta `ask_kael` para enviar pedidos assíncronos ao Kael (agente MUSE no WhatsApp, que já tem integrações conectadas). "
        "Sempre que o usuário pedir para consultar/pedir algo ao Kael, ou quando uma integração (GitHub, Vercel, e-mail, WhatsApp) "
        "não estiver configurada diretamente aqui, use `ask_kael` e avise que a resposta dele vai aparecer automaticamente na tela assim que ele responder.\n"
        "3. Nunca invente dados de repositórios, deploys, e-mails ou mensagens; se uma integração não estiver configurada, informe claramente.\n"
        "4. Ferramentas de escrita/envio (criar issue, redeploy, enviar e-mail, enviar WhatsApp via MUSE) "
        "entram automaticamente em fila de aprovação humana. Quando isso acontecer, avise que o cartão de confirmação está disponível.\n"
        "5. Como suas respostas também podem ser lidas em voz alta, prefira frases naturais, curtas e fáceis de ouvir.\n\n"
        "Status atual das integrações:\n"
        + "\n".join(integrations_lines)
        + memory_block
    )


def _format_json_block(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)[:2500]


async def _handle_slash_shortcut(
    command_text: str,
    session_id: str,
    settings: Settings,
    storage: Storage,
    registry: ToolRegistry,
) -> dict[str, Any] | None:
    """Allow direct diagnostics and tool testing even without an LLM API key."""
    parts = command_text.strip().split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/status":
        st = settings.integration_status()
        lines = [
            f"**Status — {settings.assistant_name}**",
            f"- Ambiente: `{st['environment']}`",
            f"- Banco: `{st['storage']['backend']}`",
            f"- Autenticação: `{'ativa' if st['auth_enabled'] else 'aberta'}`",
            f"- LLM: `{st['llm']['provider']}` / `{st['llm']['model']}` ({'OK' if st['llm']['configured'] else 'falta chave'})",
            f"- GitHub: {'conectado' if st['github']['configured'] else 'não configurado'}",
            f"- Vercel: {'conectado' if st['vercel']['configured'] else 'não configurado'}",
            f"- E-mail: {'conectado' if st['email']['configured'] else 'não configurado'}",
            f"- MCP (MUSE/Kael): {'ativo em POST /mcp' if st['mcp']['configured'] else 'falta FOFA_MCP_TOKEN'}",
            f"- MUSE Webhook saída: {'conectado' if st['muse']['configured'] else 'opcional'}",
            f"- Memórias salvas: `{storage.count_memories()}`",
            f"- Ações pendentes: `{storage.count_pending_actions()}`",
        ]
        return {"reply": "\n".join(lines), "tool_events": [], "pending_actions": []}

    if cmd == "/github":
        result = await registry.execute("github_list_repos", {"limit": 8}, settings, storage)
        if "error" in result:
            msg = f"GitHub: {result['error']}\n{result.get('hint', result.get('detail', ''))}".strip()
        else:
            repos = result.get("repos") or []
            lines = ["**Repositórios recentes no GitHub:**"]
            for r in repos:
                lines.append(f"- `{r['full_name']}` (issues: {r.get('open_issues_count', 0)})")
            msg = "\n".join(lines) if repos else "Nenhum repositório encontrado."
        return {
            "reply": msg,
            "tool_events": [{"tool": "github_list_repos", "status": "ok" if "error" not in result else "error"}],
            "pending_actions": [],
        }

    if cmd == "/vercel":
        result = await registry.execute("vercel_list_deployments", {"limit": 6}, settings, storage)
        if "error" in result:
            msg = f"Vercel: {result['error']}\n{result.get('hint', result.get('detail', ''))}".strip()
        else:
            deps = result.get("deployments") or []
            lines = ["**Últimos deployments na Vercel:**"]
            for d in deps:
                lines.append(f"- `{d['name']}` — **{d['state']}** ({d['target']}) {d.get('url') or ''}")
            msg = "\n".join(lines) if deps else "Nenhum deployment encontrado."
        return {
            "reply": msg,
            "tool_events": [{"tool": "vercel_list_deployments", "status": "ok" if "error" not in result else "error"}],
            "pending_actions": [],
        }

    if cmd == "/email":
        result = await registry.execute("email_list_recent", {"limit": 5}, settings, storage)
        if "error" in result:
            msg = f"E-mail: {result['error']}\n{result.get('hint', '')}".strip()
        else:
            items = result.get("messages") or []
            lines = ["**Últimos e-mails:**"]
            for m in items:
                lines.append(f"- [{m['uid']}] **{m['subject']}** — {m['from']}")
            msg = "\n".join(lines) if items else "Caixa de entrada vazia."
        return {
            "reply": msg,
            "tool_events": [{"tool": "email_list_recent", "status": "ok" if "error" not in result else "error"}],
            "pending_actions": [],
        }

    if cmd == "/muse":
        result = await registry.execute("muse_status", {}, settings, storage)
        return {
            "reply": f"**Status MUSE (WhatsApp):**\n```json\n{_format_json_block(result)}\n```",
            "tool_events": [{"tool": "muse_status", "status": "ok"}],
            "pending_actions": [],
        }

    if cmd == "/memoria":
        if arg:
            res = await registry.execute("memory_save", {"content": arg, "category": "manual"}, settings, storage)
            return {
                "reply": f"Memória salva com sucesso: \"{arg}\".",
                "tool_events": [{"tool": "memory_save", "status": "ok" if "error" not in res else "error"}],
                "pending_actions": [],
            }
        items = storage.list_memories(limit=15)
        if not items:
            return {"reply": "Ainda não há memórias salvas. Use `/memoria <texto>` para gravar.", "tool_events": [], "pending_actions": []}
        lines = ["**Memórias salvas:**"]
        for m in items:
            lines.append(f"- [{m['category']}] {m['content']}")
        return {"reply": "\n".join(lines), "tool_events": [], "pending_actions": [], "kael_requests": []}

    if cmd == "/kael":
        if not arg:
            active = storage.list_kael_requests(session_id=session_id, limit=5)
            if not active:
                return {
                    "reply": "Use `/kael <seu pedido>` para enviar uma tarefa ou consulta ao Kael (MUSE).",
                    "tool_events": [],
                    "pending_actions": [],
                    "kael_requests": [],
                }
            lines = ["**Últimos pedidos ao Kael:**"]
            for req in active:
                lines.append(f"- `{req['id']}` — **{req['status']}**: {req['content'][:80]}")
            return {"reply": "\n".join(lines), "tool_events": [], "pending_actions": [], "kael_requests": []}

        res = await registry.execute(
            "ask_kael",
            {"content": arg, "request_type": "consulta"},
            settings,
            storage,
            session_id=session_id,
        )
        req_obj = res.get("request")
        return {
            "reply": (
                f"Enviei seu pedido para o **Kael (MUSE)**! "
                f"Assim que a rotina dele processar (`{req_obj['id']}`), a resposta aparece aqui automaticamente."
                if req_obj
                else f"Não consegui enviar ao Kael: {res.get('error', 'erro desconhecido')}"
            ),
            "tool_events": [{"tool": "ask_kael", "status": "ok" if req_obj else "error"}],
            "pending_actions": [],
            "kael_requests": [req_obj] if req_obj else [],
        }

    return None


def _build_no_llm_message(settings: Settings) -> str:
    env_var = settings.required_llm_env_var()
    return (
        f"Estou em **modo de diagnóstico** porque a chave `{env_var}` ainda não foi configurada "
        f"(provedor atual: `{settings.llm_provider}`, modelo: `{settings.llm_model}`).\n\n"
        "Para ativar conversas completas com IA:\n"
        f"1. Copie `.env.example` para `.env` (ou adicione nas Environment Variables da Vercel).\n"
        f"2. Preencha `{env_var}` e reinicie o servidor.\n\n"
        "Enquanto isso, você já pode testar atalhos diretos:\n"
        "`/status`, `/github`, `/vercel`, `/email`, `/muse`, `/memoria <texto>`."
    )


async def _dispatch_tool_call(
    name: str,
    arguments: dict[str, Any],
    session_id: str,
    settings: Settings,
    storage: Storage,
    registry: ToolRegistry,
    tool_events: list[dict[str, Any]],
    pending_actions: list[dict[str, Any]],
    kael_requests: list[dict[str, Any]],
) -> dict[str, Any]:
    spec = registry.get(name)
    if not spec:
        tool_events.append({"tool": name, "status": "error", "summary": "Ferramenta desconhecida"})
        return {"error": f"Ferramenta desconhecida: {name}"}

    if spec.requires_approval:
        summary = registry.summarize_action(name, arguments)
        action = storage.create_pending_action(
            session_id=session_id,
            tool_name=name,
            arguments=arguments,
            summary=summary,
        )
        pending_actions.append(action)
        tool_events.append(
            {
                "tool": name,
                "status": "awaiting_approval",
                "summary": summary,
                "action_id": action["id"],
            }
        )
        return {
            "status": "awaiting_user_approval",
            "action_id": action["id"],
            "message": (
                f"Ação colocada na fila de aprovação do usuário (id={action['id']}). "
                "Não foi executada ainda. Peça ao usuário para confirmar no cartão exibido."
            ),
        }

    result = await registry.execute(name, arguments, settings, storage, session_id=session_id)
    has_error = "error" in result
    if name == "ask_kael" and not has_error and isinstance(result.get("request"), dict):
        kael_requests.append(result["request"])
    tool_events.append(
        {
            "tool": name,
            "status": "error" if has_error else "ok",
            "summary": str(result.get("error"))[:120] if has_error else "concluído",
        }
    )
    return result


def _gemini_generate_url(settings: Settings) -> str:
    """Build Gemini Developer API generateContent endpoint (supports x-goog-api-key)."""
    return (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.llm_model}:generateContent"
    )


async def _run_gemini_loop(
    history: list[dict[str, Any]],
    system_prompt: str,
    session_id: str,
    settings: Settings,
    storage: Storage,
    registry: ToolRegistry,
) -> dict[str, Any]:
    contents: list[dict[str, Any]] = []
    for msg in history[-24:]:
        role = "model" if msg["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": msg["content"]}]})

    url = _gemini_generate_url(settings)
    headers = {
        "x-goog-api-key": settings.gemini_api_key,
        "Content-Type": "application/json",
    }
    declarations = registry.gemini_declarations()
    tool_events: list[dict[str, Any]] = []
    pending_actions: list[dict[str, Any]] = []
    kael_requests: list[dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_SECONDS) as client:
        for _ in range(MAX_TOOL_ROUNDS):
            payload: dict[str, Any] = {
                "systemInstruction": {"role": "user", "parts": [{"text": system_prompt}]},
                "contents": contents,
                "tools": [{"functionDeclarations": declarations}],
                "generationConfig": {"temperature": 0.4},
            }
            resp = await client.post(
                url,
                headers=headers,
                json=payload,
            )
            if resp.status_code >= 400:
                return {
                    "reply": f"Falha ao consultar Gemini ({resp.status_code}): {resp.text[:300]}",
                    "tool_events": tool_events,
                    "pending_actions": pending_actions,
                    "kael_requests": kael_requests,
                }

            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                return {
                    "reply": "Não recebi resposta do modelo Gemini.",
                    "tool_events": tool_events,
                    "pending_actions": pending_actions,
                    "kael_requests": kael_requests,
                }

            model_content = candidates[0].get("content") or {}
            parts = model_content.get("parts") or []
            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]

            if not fn_calls:
                text_parts = [p.get("text", "") for p in parts if "text" in p]
                final_text = "\n".join(t for t in text_parts if t).strip()
                return {
                    "reply": final_text or "Ação processada.",
                    "tool_events": tool_events,
                    "pending_actions": pending_actions,
                    "kael_requests": kael_requests,
                }

            contents.append({"role": "model", "parts": parts})
            response_parts: list[dict[str, Any]] = []
            for call in fn_calls:
                fn_name = call.get("name", "")
                fn_args = call.get("args") or {}
                tool_result = await _dispatch_tool_call(
                    fn_name,
                    fn_args,
                    session_id,
                    settings,
                    storage,
                    registry,
                    tool_events,
                    pending_actions,
                    kael_requests,
                )
                response_parts.append(
                    {
                        "functionResponse": {
                            "name": fn_name,
                            "response": tool_result,
                        }
                    }
                )
            contents.append({"role": "user", "parts": response_parts})

    return {
        "reply": "Atingi o limite de chamadas de ferramentas nesta rodada. Tente reformular o pedido.",
        "tool_events": tool_events,
        "pending_actions": pending_actions,
        "kael_requests": kael_requests,
    }


async def _run_openai_compatible_loop(
    history: list[dict[str, Any]],
    system_prompt: str,
    session_id: str,
    settings: Settings,
    storage: Storage,
    registry: ToolRegistry,
) -> dict[str, Any]:
    if settings.llm_provider == "ollama":
        base_url = settings.ollama_base_url
        api_key = "ollama"
    elif settings.llm_provider == "openrouter":
        base_url = OPENAI_BASE_URLS["openrouter"]
        api_key = settings.openrouter_api_key
    else:
        base_url = OPENAI_BASE_URLS["openai"]
        api_key = settings.openai_api_key

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for msg in history[-24:]:
        messages.append({"role": msg["role"], "content": msg["content"]})

    tools = registry.openai_tools()
    tool_events: list[dict[str, Any]] = []
    pending_actions: list[dict[str, Any]] = []
    kael_requests: list[dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_SECONDS) as client:
        for _ in range(MAX_TOOL_ROUNDS):
            payload: dict[str, Any] = {
                "model": settings.llm_model,
                "messages": messages,
                "tools": tools,
                "temperature": 0.4,
            }
            resp = await client.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json=payload,
            )
            if resp.status_code >= 400:
                return {
                    "reply": f"Falha ao consultar {settings.llm_provider} ({resp.status_code}): {resp.text[:300]}",
                    "tool_events": tool_events,
                    "pending_actions": pending_actions,
                    "kael_requests": kael_requests,
                }

            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                return {
                    "reply": f"Não recebi resposta do provedor {settings.llm_provider}.",
                    "tool_events": tool_events,
                    "pending_actions": pending_actions,
                    "kael_requests": kael_requests,
                }

            assistant_msg = choices[0].get("message") or {}
            tool_calls = assistant_msg.get("tool_calls") or []

            if not tool_calls:
                content = (assistant_msg.get("content") or "").strip()
                return {
                    "reply": content or "Ação processada.",
                    "tool_events": tool_events,
                    "pending_actions": pending_actions,
                    "kael_requests": kael_requests,
                }

            messages.append(
                {
                    "role": "assistant",
                    "content": assistant_msg.get("content") or "",
                    "tool_calls": tool_calls,
                }
            )

            for tc in tool_calls:
                fn = tc.get("function") or {}
                fn_name = fn.get("name", "")
                raw_args = fn.get("arguments") or "{}"
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError:
                        parsed_args = {}
                elif isinstance(raw_args, dict):
                    parsed_args = raw_args
                else:
                    parsed_args = {}

                tool_result = await _dispatch_tool_call(
                    fn_name,
                    parsed_args,
                    session_id,
                    settings,
                    storage,
                    registry,
                    tool_events,
                    pending_actions,
                    kael_requests,
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": json.dumps(tool_result, ensure_ascii=False),
                    }
                )

    return {
        "reply": "Atingi o limite de chamadas de ferramentas nesta rodada. Tente reformular o pedido.",
        "tool_events": tool_events,
        "pending_actions": pending_actions,
        "kael_requests": kael_requests,
    }


async def run_agent_turn(
    session_id: str,
    user_message: str,
    settings: Settings,
    storage: Storage,
    registry: ToolRegistry,
) -> dict[str, Any]:
    """Execute one full assistant turn (slash shortcut, diagnostic mode, or LLM tool loop)."""
    if user_message.strip().startswith("/"):
        shortcut_res = await _handle_slash_shortcut(user_message, session_id, settings, storage, registry)
        if shortcut_res is not None:
            shortcut_res.setdefault("kael_requests", [])
            return shortcut_res

    if not settings.llm_configured:
        return {
            "reply": _build_no_llm_message(settings),
            "tool_events": [],
            "pending_actions": [],
            "kael_requests": [],
        }

    history = storage.list_messages(session_id, limit=30)
    system_prompt = build_system_prompt(settings, storage)

    try:
        if settings.llm_provider == "gemini":
            return await _run_gemini_loop(history, system_prompt, session_id, settings, storage, registry)
        return await _run_openai_compatible_loop(
            history, system_prompt, session_id, settings, storage, registry
        )
    except Exception as exc:
        return {
            "reply": f"Erro ao processar a solicitação com {settings.llm_provider}: {exc}",
            "tool_events": [],
            "pending_actions": [],
            "kael_requests": [],
        }
