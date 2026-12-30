"""Vercel REST API integration tools."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import Settings

VERCEL_API_BASE = "https://api.vercel.com"
TIMEOUT_SECONDS = 15.0


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def _base_params(settings: Settings, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if settings.vercel_team_id:
        params["teamId"] = settings.vercel_team_id
    if extra:
        params.update(extra)
    return params


def _ms_to_iso(value: Any) -> str | None:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc).isoformat()
    return str(value) if value else None


def _not_configured_error() -> dict[str, Any]:
    return {
        "error": "Vercel não configurada.",
        "hint": "Defina VERCEL_TOKEN no .env local ou nas variáveis de ambiente da Vercel.",
    }


async def vercel_list_projects(settings: Settings, limit: int = 10) -> dict[str, Any]:
    if not settings.vercel_configured:
        return _not_configured_error()

    cap = max(1, min(int(limit or 10), 30))
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{VERCEL_API_BASE}/v9/projects",
            headers=_headers(settings.vercel_token),
            params=_base_params(settings, {"limit": cap}),
        )
    if resp.status_code >= 400:
        return {"error": f"Vercel API ({resp.status_code})", "detail": resp.text[:400]}

    data = resp.json()
    projects = []
    for p in data.get("projects") or []:
        projects.append(
            {
                "id": p.get("id"),
                "name": p.get("name"),
                "framework": p.get("framework"),
                "updated_at": _ms_to_iso(p.get("updatedAt")),
                "latest_deployment": (
                    (p.get("latestDeployments") or [{}])[0].get("readyState")
                    if p.get("latestDeployments")
                    else None
                ),
            }
        )
    return {"count": len(projects), "projects": projects}


async def vercel_list_deployments(
    settings: Settings,
    project_id: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    if not settings.vercel_configured:
        return _not_configured_error()

    cap = max(1, min(int(limit or 8), 25))
    extra: dict[str, Any] = {"limit": cap}
    if project_id:
        extra["projectId"] = project_id.strip()

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{VERCEL_API_BASE}/v6/deployments",
            headers=_headers(settings.vercel_token),
            params=_base_params(settings, extra),
        )
    if resp.status_code >= 400:
        return {"error": f"Vercel API ({resp.status_code})", "detail": resp.text[:400]}

    data = resp.json()
    deployments = []
    for d in data.get("deployments") or []:
        meta = d.get("meta") or {}
        deployments.append(
            {
                "uid": d.get("uid"),
                "name": d.get("name"),
                "url": f"https://{d['url']}" if d.get("url") else None,
                "state": d.get("readyState") or d.get("state"),
                "target": d.get("target") or "preview",
                "created_at": _ms_to_iso(d.get("created")),
                "commit_message": meta.get("githubCommitMessage") or meta.get("gitlabCommitMessage"),
                "branch": meta.get("githubCommitRef") or meta.get("gitlabCommitRef"),
            }
        )
    return {"count": len(deployments), "deployments": deployments}


async def vercel_get_deployment_logs(
    settings: Settings,
    deployment_id: str,
    limit: int = 30,
) -> dict[str, Any]:
    if not settings.vercel_configured:
        return _not_configured_error()

    dep_id = (deployment_id or "").strip()
    if not dep_id:
        return {"error": "Informe o deployment_id."}

    cap = max(1, min(int(limit or 30), 100))
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{VERCEL_API_BASE}/v3/deployments/{dep_id}/events",
            headers=_headers(settings.vercel_token),
            params=_base_params(settings),
        )
    if resp.status_code >= 400:
        return {"error": f"Vercel API ({resp.status_code})", "detail": resp.text[:400]}

    raw_events = resp.json()
    if not isinstance(raw_events, list):
        return {"deployment_id": dep_id, "events": []}

    events = []
    for ev in raw_events[-cap:]:
        payload = ev.get("payload") or {}
        text = ev.get("text") or payload.get("text") or ""
        if not text:
            continue
        events.append(
            {
                "type": ev.get("type"),
                "text": str(text)[:400],
                "created": _ms_to_iso(ev.get("created")),
            }
        )
    return {"deployment_id": dep_id, "count": len(events), "events": events}


async def vercel_redeploy(
    settings: Settings,
    deployment_id: str,
    name: str,
    target: str = "production",
) -> dict[str, Any]:
    if not settings.vercel_configured:
        return _not_configured_error()

    dep_id = (deployment_id or "").strip()
    proj_name = (name or "").strip()
    if not dep_id or not proj_name:
        return {"error": "deployment_id e name são obrigatórios para redeploy."}

    payload: dict[str, Any] = {
        "deploymentId": dep_id,
        "name": proj_name,
    }
    if target in {"production", "preview"}:
        payload["target"] = target

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.post(
            f"{VERCEL_API_BASE}/v13/deployments",
            headers=_headers(settings.vercel_token),
            params=_base_params(settings),
            json=payload,
        )
    if resp.status_code >= 400:
        return {"error": f"Vercel API ({resp.status_code})", "detail": resp.text[:400]}

    data = resp.json()
    return {
        "triggered": True,
        "id": data.get("id"),
        "name": data.get("name"),
        "url": f"https://{data['url']}" if data.get("url") else None,
        "readyState": data.get("readyState") or data.get("status"),
    }
