"""Central tool registry with OpenAI and Gemini schema serializers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.config import Settings
from app.storage import Storage
from app.tools import email_tool, github_tool, kael_tool, memory_tool, muse_tool, vercel_tool

ToolHandler = Callable[..., Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    requires_approval: bool
    handler: ToolHandler
    summary_template: Callable[[dict[str, Any]], str] | None = None


def _strip_additional_properties(schema: Any) -> Any:
    """Recursively remove keys rejected by Gemini functionDeclarations schemas."""
    if isinstance(schema, dict):
        return {
            k: _strip_additional_properties(v)
            for k, v in schema.items()
            if k != "additionalProperties"
        }
    if isinstance(schema, list):
        return [_strip_additional_properties(item) for item in schema]
    return schema


def build_default_registry() -> "ToolRegistry":
    """Register all 15 built-in JARVIS tools across GitHub, Vercel, E-mail, Memory, and MUSE."""
    specs = [
        # --- GitHub (4) ---
        ToolSpec(
            name="github_list_repos",
            description="Lista os repositórios mais recentes do usuário no GitHub.",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Quantidade máxima de repositórios (1 a 30).",
                    }
                },
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: github_tool.github_list_repos(settings, **kw),
        ),
        ToolSpec(
            name="github_list_issues_prs",
            description="Lista issues e pull requests de um repositório GitHub (owner/repo).",
            parameters={
                "type": "object",
                "properties": {
                    "repo": {
                        "type": "string",
                        "description": "Repositório no formato owner/repo (ou apenas nome se GITHUB_DEFAULT_OWNER estiver definido).",
                    },
                    "state": {
                        "type": "string",
                        "enum": ["open", "closed", "all"],
                        "description": "Estado das issues/PRs.",
                    },
                    "limit": {"type": "integer", "description": "Máximo de itens (1 a 30)."},
                },
                "required": ["repo"],
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: github_tool.github_list_issues_prs(settings, **kw),
        ),
        ToolSpec(
            name="github_recent_activity",
            description="Consulta os últimos commits e execuções de GitHub Actions de um repositório.",
            parameters={
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Repositório owner/repo."},
                    "limit": {"type": "integer", "description": "Máximo de commits/runs (1 a 15)."},
                },
                "required": ["repo"],
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: github_tool.github_recent_activity(settings, **kw),
        ),
        ToolSpec(
            name="github_create_issue",
            description="Cria uma nova issue em um repositório GitHub. Requer aprovação explícita do usuário.",
            parameters={
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "Repositório owner/repo."},
                    "title": {"type": "string", "description": "Título da issue."},
                    "body": {"type": "string", "description": "Descrição detalhada da issue."},
                },
                "required": ["repo", "title"],
            },
            requires_approval=True,
            handler=lambda settings, storage, **kw: github_tool.github_create_issue(settings, **kw),
            summary_template=lambda a: (
                f"Criar issue no GitHub ({a.get('repo', '?')}): \"{a.get('title', '')}\""
            ),
        ),
        # --- Vercel (4) ---
        ToolSpec(
            name="vercel_list_projects",
            description="Lista projetos da conta/time na Vercel.",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Máximo de projetos (1 a 30)."}
                },
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: vercel_tool.vercel_list_projects(settings, **kw),
        ),
        ToolSpec(
            name="vercel_list_deployments",
            description="Lista os deployments recentes da Vercel com status, URL, branch e commit.",
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {
                        "type": "string",
                        "description": "Opcional: ID do projeto Vercel para filtrar.",
                    },
                    "limit": {"type": "integer", "description": "Máximo de deployments (1 a 25)."},
                },
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: vercel_tool.vercel_list_deployments(settings, **kw),
        ),
        ToolSpec(
            name="vercel_get_deployment_logs",
            description="Obtém os últimos logs/eventos de build de um deployment específico na Vercel.",
            parameters={
                "type": "object",
                "properties": {
                    "deployment_id": {"type": "string", "description": "ID/UID do deployment na Vercel."},
                    "limit": {"type": "integer", "description": "Quantidade máxima de linhas (1 a 100)."},
                },
                "required": ["deployment_id"],
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: vercel_tool.vercel_get_deployment_logs(settings, **kw),
        ),
        ToolSpec(
            name="vercel_redeploy",
            description="Dispara um redeploy na Vercel. Requer aprovação explícita do usuário.",
            parameters={
                "type": "object",
                "properties": {
                    "deployment_id": {"type": "string", "description": "ID do deployment base."},
                    "name": {"type": "string", "description": "Nome do projeto na Vercel."},
                    "target": {
                        "type": "string",
                        "enum": ["production", "preview"],
                        "description": "Ambiente destino do redeploy.",
                    },
                },
                "required": ["deployment_id", "name"],
            },
            requires_approval=True,
            handler=lambda settings, storage, **kw: vercel_tool.vercel_redeploy(settings, **kw),
            summary_template=lambda a: (
                f"Redeploy na Vercel do projeto {a.get('name', '?')} "
                f"(target={a.get('target', 'production')}, base={a.get('deployment_id', '?')})"
            ),
        ),
        # --- E-mail (4) ---
        ToolSpec(
            name="email_list_recent",
            description="Lista os e-mails mais recentes da caixa de entrada via IMAP.",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Quantidade máxima de e-mails (1 a 20)."},
                    "unread_only": {"type": "boolean", "description": "Se true, retorna apenas não lidos."},
                    "folder": {"type": "string", "description": "Pasta IMAP (padrão: INBOX)."},
                },
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: email_tool.email_list_recent(settings, **kw),
        ),
        ToolSpec(
            name="email_search",
            description="Pesquisa e-mails via IMAP por assunto, remetente ou texto.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Termo de busca."},
                    "limit": {"type": "integer", "description": "Máximo de resultados (1 a 20)."},
                    "folder": {"type": "string", "description": "Pasta IMAP (padrão: INBOX)."},
                },
                "required": ["query"],
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: email_tool.email_search(settings, **kw),
        ),
        ToolSpec(
            name="email_read_message",
            description="Lê o conteúdo completo de um e-mail pelo seu UID IMAP.",
            parameters={
                "type": "object",
                "properties": {
                    "uid": {"type": "string", "description": "UID retornado por email_list_recent ou email_search."},
                    "folder": {"type": "string", "description": "Pasta IMAP (padrão: INBOX)."},
                },
                "required": ["uid"],
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: email_tool.email_read_message(settings, **kw),
        ),
        ToolSpec(
            name="email_send",
            description="Envia um e-mail via SMTP. Requer aprovação explícita do usuário.",
            parameters={
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "E-mail destinatário."},
                    "subject": {"type": "string", "description": "Assunto do e-mail."},
                    "body": {"type": "string", "description": "Corpo do e-mail em texto puro."},
                },
                "required": ["to", "subject", "body"],
            },
            requires_approval=True,
            handler=lambda settings, storage, **kw: email_tool.email_send(settings, **kw),
            summary_template=lambda a: (
                f"Enviar e-mail para {a.get('to', '?')} — Assunto: \"{a.get('subject', '')}\""
            ),
        ),
        # --- Memory (2) ---
        ToolSpec(
            name="memory_save",
            description="Salva uma informação durável, preferência ou contexto importante do usuário na memória.",
            parameters={
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "Fato ou preferência a lembrar."},
                    "category": {
                        "type": "string",
                        "description": "Categoria curta (ex.: preferencia, projeto, contato, rotina).",
                    },
                },
                "required": ["content"],
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: memory_tool.memory_save(storage, **kw),
        ),
        ToolSpec(
            name="memory_search",
            description="Pesquisa fatos e preferências salvas na memória de longo prazo.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Termo de busca (vazio retorna memórias recentes)."}
                },
            },
            requires_approval=False,
            handler=lambda settings, storage, **kw: memory_tool.memory_search(storage, **kw),
        ),
        # --- MUSE / WhatsApp Agent (2) ---
        ToolSpec(
            name="muse_status",
            description="Verifica o status de conexão com o agente MUSE (WhatsApp).",
            parameters={"type": "object", "properties": {}},
            requires_approval=False,
            handler=lambda settings, storage, **kw: muse_tool.muse_status(settings),
        ),
        ToolSpec(
            name="muse_send_message",
            description="Envia uma mensagem via agente MUSE (WhatsApp). Requer aprovação explícita do usuário.",
            parameters={
                "type": "object",
                "properties": {
                    "recipient": {"type": "string", "description": "Número ou identificador do contato no WhatsApp."},
                    "message": {"type": "string", "description": "Texto da mensagem a enviar."},
                },
                "required": ["recipient", "message"],
            },
            requires_approval=True,
            handler=lambda settings, storage, **kw: muse_tool.muse_send_message(settings, **kw),
            summary_template=lambda a: (
                f"Enviar mensagem no WhatsApp (via MUSE) para {a.get('recipient', '?')}"
            ),
        ),
        # --- Kael / MUSE Relay (1) ---
        ToolSpec(
            name="ask_kael",
            description=(
                "Envia um pedido assíncrono para o Kael (agente MUSE do WhatsApp que já tem integrações "
                "conectadas). A resposta do Kael aparece automaticamente nesta conversa assim que a "
                "rotina agendada dele processar o pedido."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "Descrição clara e completa do pedido para o Kael executar ou consultar.",
                    },
                    "request_type": {
                        "type": "string",
                        "enum": ["consulta", "relatorio", "whatsapp", "email", "github", "vercel", "geral"],
                        "description": "Tipo do pedido enviado ao Kael.",
                    },
                },
                "required": ["content"],
            },
            requires_approval=False,
            handler=lambda settings, storage, session_id="", **kw: kael_tool.ask_kael(
                storage, session_id=session_id, **kw
            ),
        ),
    ]
    return ToolRegistry(specs)


class ToolRegistry:
    def __init__(self, specs: list[ToolSpec]) -> None:
        self._specs: dict[str, ToolSpec] = {spec.name: spec for spec in specs}

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def all_specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def summarize_action(self, name: str, arguments: dict[str, Any]) -> str:
        spec = self.get(name)
        if spec and spec.summary_template:
            try:
                return spec.summary_template(arguments)
            except Exception:
                pass
        return f"Executar ação sensível: {name}"

    def openai_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": _strip_additional_properties(spec.parameters),
                },
            }
            for spec in self._specs.values()
        ]

    def gemini_declarations(self) -> list[dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": _strip_additional_properties(spec.parameters),
            }
            for spec in self._specs.values()
        ]

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        settings: Settings,
        storage: Storage,
        session_id: str = "",
    ) -> dict[str, Any]:
        spec = self.get(name)
        if not spec:
            return {"error": f"Ferramenta desconhecida: {name}"}
        try:
            extra = {"session_id": session_id} if name == "ask_kael" else {}
            result = await spec.handler(settings, storage, **extra, **(arguments or {}))
            if not isinstance(result, dict):
                return {"result": result}
            return result
        except TypeError as exc:
            return {"error": f"Parâmetros inválidos para {name}: {exc}"}
        except Exception as exc:
            return {"error": f"Erro ao executar {name}: {exc}"}
