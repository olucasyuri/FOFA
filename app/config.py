"""Dynamic configuration loaded from environment variables and optional .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load local .env if present; never override explicitly set environment variables.
load_dotenv(PROJECT_ROOT / ".env", override=False)

DEFAULT_MODELS = {
    "gemini": "gemini-3.5-flash-lite",
    "openai": "gpt-4o-mini",
    "openrouter": "google/gemini-2.5-flash",
    "ollama": "llama3.1",
}


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _env_first(names: tuple[str, ...], default: str = "") -> str:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    assistant_name: str
    access_key: str
    is_vercel: bool

    supabase_url: str
    supabase_secret_key: str

    llm_provider: str
    llm_model: str
    gemini_api_key: str
    openai_api_key: str
    openrouter_api_key: str
    ollama_base_url: str

    github_token: str
    github_default_owner: str

    vercel_token: str
    vercel_team_id: str

    email_address: str
    email_password: str
    email_imap_host: str
    email_imap_port: int
    email_smtp_host: str
    email_smtp_port: int

    muse_webhook_url: str
    muse_api_key: str
    muse_webhook_secret: str
    mcp_token: str

    db_path: Path

    @property
    def jarvis_name(self) -> str:
        """Backward-compatible alias."""
        return self.assistant_name

    @property
    def jarvis_access_key(self) -> str:
        """Backward-compatible alias."""
        return self.access_key

    @property
    def supabase_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_secret_key)

    @property
    def llm_configured(self) -> bool:
        if self.llm_provider == "gemini":
            return bool(self.gemini_api_key)
        if self.llm_provider == "openai":
            return bool(self.openai_api_key)
        if self.llm_provider == "openrouter":
            return bool(self.openrouter_api_key)
        if self.llm_provider == "ollama":
            return bool(self.ollama_base_url)
        return False

    @property
    def github_configured(self) -> bool:
        return bool(self.github_token)

    @property
    def vercel_configured(self) -> bool:
        return bool(self.vercel_token)

    @property
    def email_configured(self) -> bool:
        return bool(self.email_address and self.email_password and self.email_imap_host)

    @property
    def muse_configured(self) -> bool:
        return bool(self.muse_webhook_url)

    @property
    def mcp_configured(self) -> bool:
        return bool(self.mcp_token)

    def required_llm_env_var(self) -> str:
        mapping = {
            "gemini": "GEMINI_API_KEY",
            "openai": "OPENAI_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            "ollama": "OLLAMA_BASE_URL",
        }
        return mapping.get(self.llm_provider, "GEMINI_API_KEY")

    def integration_status(self) -> dict:
        """Return safe status summary (never exposes raw secrets or tokens)."""
        return {
            "name": self.assistant_name,
            "environment": "vercel" if self.is_vercel else "local",
            "auth_enabled": bool(self.access_key),
            "storage": {
                "backend": "supabase" if self.supabase_configured else "sqlite",
                "supabase_configured": self.supabase_configured,
            },
            "llm": {
                "configured": self.llm_configured,
                "provider": self.llm_provider,
                "model": self.llm_model,
            },
            "github": {
                "configured": self.github_configured,
                "default_owner_set": bool(self.github_default_owner),
            },
            "vercel": {
                "configured": self.vercel_configured,
                "team_scoped": bool(self.vercel_team_id),
            },
            "email": {
                "configured": self.email_configured,
                "imap_host": self.email_imap_host if self.email_configured else "",
            },
            "muse": {
                "configured": self.muse_configured,
                "inbound_secret_configured": bool(self.muse_webhook_secret),
            },
            "mcp": {
                "configured": self.mcp_configured,
                "endpoint": "/mcp",
            },
        }


def resolve_db_path(is_vercel: bool) -> Path:
    explicit = _env_first(("FOFA_DB_PATH", "JARVIS_DB_PATH"))
    if explicit:
        return Path(explicit)
    if is_vercel:
        return Path("/tmp/fofa.db")
    return PROJECT_ROOT / "data" / "fofa.db"


def get_settings() -> Settings:
    """Build current Settings snapshot from environment variables."""
    is_vercel = bool(_env("VERCEL"))
    provider = _env("LLM_PROVIDER", "gemini").lower()
    if provider not in DEFAULT_MODELS:
        provider = "gemini"
    model = _env("LLM_MODEL") or DEFAULT_MODELS[provider]

    return Settings(
        assistant_name=_env_first(("FOFA_NAME", "JARVIS_NAME"), "FOFA"),
        access_key=_env_first(("FOFA_ACCESS_KEY", "JARVIS_ACCESS_KEY")),
        is_vercel=is_vercel,
        supabase_url=_env("SUPABASE_URL").rstrip("/"),
        supabase_secret_key=_env_first(("SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY")),
        llm_provider=provider,
        llm_model=model,
        gemini_api_key=_env("GEMINI_API_KEY"),
        openai_api_key=_env("OPENAI_API_KEY"),
        openrouter_api_key=_env("OPENROUTER_API_KEY"),
        ollama_base_url=_env("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/"),
        github_token=_env("GITHUB_TOKEN"),
        github_default_owner=_env("GITHUB_DEFAULT_OWNER"),
        vercel_token=_env("VERCEL_TOKEN"),
        vercel_team_id=_env("VERCEL_TEAM_ID"),
        email_address=_env("EMAIL_ADDRESS"),
        email_password=_env("EMAIL_PASSWORD"),
        email_imap_host=_env("EMAIL_IMAP_HOST", "imap.gmail.com"),
        email_imap_port=_env_int("EMAIL_IMAP_PORT", 993),
        email_smtp_host=_env("EMAIL_SMTP_HOST", "smtp.gmail.com"),
        email_smtp_port=_env_int("EMAIL_SMTP_PORT", 465),
        muse_webhook_url=_env("MUSE_WEBHOOK_URL"),
        muse_api_key=_env("MUSE_API_KEY"),
        muse_webhook_secret=_env("MUSE_WEBHOOK_SECRET"),
        mcp_token=_env_first(("FOFA_MCP_TOKEN", "MCP_BEARER_TOKEN")),
        db_path=resolve_db_path(is_vercel),
    )
