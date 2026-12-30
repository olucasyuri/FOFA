"""GitHub REST API integration tools."""

from __future__ import annotations

from typing import Any

import httpx

from app.config import Settings

GITHUB_API_BASE = "https://api.github.com"
TIMEOUT_SECONDS = 15.0


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "FOFA-Assistant/0.2",
    }


def _resolve_repo(repo: str, default_owner: str) -> str:
    clean = (repo or "").strip().strip("/")
    if "/" in clean:
        return clean
    if default_owner and clean:
        return f"{default_owner.strip('/')}/{clean}"
    return clean


def _not_configured_error() -> dict[str, Any]:
    return {
        "error": "GitHub não configurado.",
        "hint": "Defina GITHUB_TOKEN no .env local ou nas variáveis de ambiente da Vercel.",
    }


async def github_list_repos(settings: Settings, limit: int = 10) -> dict[str, Any]:
    if not settings.github_configured:
        return _not_configured_error()

    per_page = max(1, min(int(limit or 10), 30))
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{GITHUB_API_BASE}/user/repos",
            headers=_headers(settings.github_token),
            params={"sort": "updated", "direction": "desc", "per_page": per_page},
        )
    if resp.status_code >= 400:
        return {"error": f"GitHub API ({resp.status_code})", "detail": resp.text[:400]}

    items = resp.json()
    repos = [
        {
            "name": r.get("name"),
            "full_name": r.get("full_name"),
            "private": r.get("private"),
            "description": r.get("description"),
            "html_url": r.get("html_url"),
            "updated_at": r.get("updated_at"),
            "open_issues_count": r.get("open_issues_count"),
            "default_branch": r.get("default_branch"),
        }
        for r in items
    ]
    return {"count": len(repos), "repos": repos}


async def github_list_issues_prs(
    settings: Settings,
    repo: str,
    state: str = "open",
    limit: int = 10,
) -> dict[str, Any]:
    if not settings.github_configured:
        return _not_configured_error()

    full_repo = _resolve_repo(repo, settings.github_default_owner)
    if "/" not in full_repo:
        return {
            "error": "Informe o repositório no formato owner/repo ou defina GITHUB_DEFAULT_OWNER."
        }

    per_page = max(1, min(int(limit or 10), 30))
    valid_state = state if state in {"open", "closed", "all"} else "open"

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.get(
            f"{GITHUB_API_BASE}/repos/{full_repo}/issues",
            headers=_headers(settings.github_token),
            params={"state": valid_state, "per_page": per_page, "sort": "updated"},
        )
    if resp.status_code >= 400:
        return {"error": f"GitHub API ({resp.status_code})", "detail": resp.text[:400]}

    items = []
    for item in resp.json():
        is_pr = "pull_request" in item
        items.append(
            {
                "number": item.get("number"),
                "type": "pull_request" if is_pr else "issue",
                "title": item.get("title"),
                "state": item.get("state"),
                "author": (item.get("user") or {}).get("login"),
                "updated_at": item.get("updated_at"),
                "html_url": item.get("html_url"),
            }
        )
    return {"repo": full_repo, "count": len(items), "items": items}


async def github_recent_activity(
    settings: Settings,
    repo: str,
    limit: int = 5,
) -> dict[str, Any]:
    if not settings.github_configured:
        return _not_configured_error()

    full_repo = _resolve_repo(repo, settings.github_default_owner)
    if "/" not in full_repo:
        return {
            "error": "Informe o repositório no formato owner/repo ou defina GITHUB_DEFAULT_OWNER."
        }

    per_page = max(1, min(int(limit or 5), 15))
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        commits_resp = await client.get(
            f"{GITHUB_API_BASE}/repos/{full_repo}/commits",
            headers=_headers(settings.github_token),
            params={"per_page": per_page},
        )
        runs_resp = await client.get(
            f"{GITHUB_API_BASE}/repos/{full_repo}/actions/runs",
            headers=_headers(settings.github_token),
            params={"per_page": per_page},
        )

    commits = []
    if commits_resp.status_code < 400:
        for c in commits_resp.json():
            commit_obj = c.get("commit") or {}
            author_obj = commit_obj.get("author") or {}
            commits.append(
                {
                    "sha": (c.get("sha") or "")[:7],
                    "message": (commit_obj.get("message") or "").splitlines()[0],
                    "author": author_obj.get("name"),
                    "date": author_obj.get("date"),
                    "html_url": c.get("html_url"),
                }
            )

    runs = []
    if runs_resp.status_code < 400:
        for r in (runs_resp.json().get("workflow_runs") or []):
            runs.append(
                {
                    "id": r.get("id"),
                    "name": r.get("name"),
                    "status": r.get("status"),
                    "conclusion": r.get("conclusion"),
                    "branch": r.get("head_branch"),
                    "created_at": r.get("created_at"),
                    "html_url": r.get("html_url"),
                }
            )

    result: dict[str, Any] = {
        "repo": full_repo,
        "commits": commits,
        "workflow_runs": runs,
    }
    if commits_resp.status_code >= 400:
        result["commits_error"] = f"GitHub API ({commits_resp.status_code})"
    if runs_resp.status_code >= 400:
        result["workflow_runs_error"] = f"GitHub API ({runs_resp.status_code})"
    return result


async def github_create_issue(
    settings: Settings,
    repo: str,
    title: str,
    body: str = "",
) -> dict[str, Any]:
    if not settings.github_configured:
        return _not_configured_error()

    full_repo = _resolve_repo(repo, settings.github_default_owner)
    if "/" not in full_repo:
        return {
            "error": "Informe o repositório no formato owner/repo ou defina GITHUB_DEFAULT_OWNER."
        }
    clean_title = (title or "").strip()
    if not clean_title:
        return {"error": "O título da issue é obrigatório."}

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        resp = await client.post(
            f"{GITHUB_API_BASE}/repos/{full_repo}/issues",
            headers=_headers(settings.github_token),
            json={"title": clean_title, "body": body or ""},
        )
    if resp.status_code >= 400:
        return {"error": f"GitHub API ({resp.status_code})", "detail": resp.text[:400]}

    data = resp.json()
    return {
        "created": True,
        "repo": full_repo,
        "number": data.get("number"),
        "title": data.get("title"),
        "html_url": data.get("html_url"),
    }
