"""Storage backends: Supabase PostgREST (cloud) and SQLite (local/fallback)."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import httpx

from app.config import Settings


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sanitize_search_term(query: str) -> str:
    """Remove characters that carry special meaning in PostgREST filter syntax."""
    return re.sub(r"[,()*]", " ", (query or "")).strip()


def _parse_content_range_total(header_value: str | None) -> int:
    if not header_value or "/" not in header_value:
        return 0
    total = header_value.rsplit("/", 1)[-1].strip()
    if total == "*":
        return 0
    try:
        return int(total)
    except ValueError:
        return 0


class SQLiteStorage:
    """Lightweight SQLite persistence safe for local use and Vercel /tmp fallback."""

    backend = "sqlite"

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tool_events TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pending_actions (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    arguments TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result TEXT,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS kael_requests (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    request_type TEXT NOT NULL DEFAULT 'consulta',
                    content TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    response TEXT,
                    created_at TEXT NOT NULL,
                    claimed_at TEXT,
                    responded_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_messages_session_created
                    ON messages(session_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_pending_actions_status
                    ON pending_actions(status, created_at);
                CREATE INDEX IF NOT EXISTS idx_kael_requests_status_created
                    ON kael_requests(status, created_at);
                CREATE INDEX IF NOT EXISTS idx_kael_requests_session_created
                    ON kael_requests(session_id, created_at);
                """
            )

    # --- Sessions ---

    def create_session(self, title: str = "Nova conversa", session_id: str | None = None) -> dict[str, Any]:
        sid = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        clean_title = (title or "Nova conversa").strip()[:80]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO sessions (id, title, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (sid, clean_title, now, now),
            )
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
        return dict(row)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def ensure_session(self, session_id: str | None, title_hint: str = "Nova conversa") -> dict[str, Any]:
        if session_id:
            existing = self.get_session(session_id)
            if existing:
                return existing
            return self.create_session(title=title_hint, session_id=session_id)
        return self.create_session(title=title_hint)

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count
                FROM sessions s
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                (max(1, min(limit, 100)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_session_title(self, session_id: str, title: str) -> None:
        clean_title = title.strip()[:80] or "Nova conversa"
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                (clean_title, _utc_now(), session_id),
            )

    def delete_session(self, session_id: str) -> bool:
        with self._connect() as conn:
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM pending_actions WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM kael_requests WHERE session_id = ?", (session_id,))
            cursor = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        return cursor.rowcount > 0

    # --- Messages ---

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        tool_events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        events_json = json.dumps(tool_events, ensure_ascii=False) if tool_events else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO messages (id, session_id, role, content, tool_events, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (msg_id, session_id, role, content, events_json, now),
            )
            conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now, session_id))
        return {
            "id": msg_id,
            "session_id": session_id,
            "role": role,
            "content": content,
            "tool_events": tool_events or [],
            "created_at": now,
        }

    def list_messages(self, session_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM messages
                WHERE session_id = ?
                ORDER BY created_at ASC, rowid ASC
                LIMIT ?
                """,
                (session_id, max(1, min(limit, 500))),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            raw_events = item.get("tool_events")
            if raw_events:
                try:
                    item["tool_events"] = json.loads(raw_events)
                except json.JSONDecodeError:
                    item["tool_events"] = []
            else:
                item["tool_events"] = []
            result.append(item)
        return result

    # --- Memories ---

    def save_memory(self, content: str, category: str = "general") -> dict[str, Any]:
        mem_id = f"mem_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        clean_content = content.strip()
        clean_category = (category or "general").strip().lower()[:40]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories (id, category, content, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (mem_id, clean_category, clean_content, now),
            )
        return {
            "id": mem_id,
            "category": clean_category,
            "content": clean_content,
            "created_at": now,
        }

    def list_memories(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM memories
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (max(1, min(limit, 200)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def search_memories(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        clean = query.strip()
        if not clean:
            return self.list_memories(limit=limit)
        pattern = f"%{clean}%"
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE content LIKE ? OR category LIKE ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (pattern, pattern, max(1, min(limit, 100))),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_memory(self, memory_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return cursor.rowcount > 0

    def count_memories(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM memories").fetchone()
        return int(row["cnt"]) if row else 0

    # --- Pending Actions (Human-in-the-loop) ---

    def _hydrate_action(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["arguments"] = json.loads(item["arguments"]) if item.get("arguments") else {}
        except json.JSONDecodeError:
            item["arguments"] = {}
        if item.get("result"):
            try:
                item["result"] = json.loads(item["result"])
            except json.JSONDecodeError:
                pass
        return item

    def create_pending_action(
        self,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        summary: str,
    ) -> dict[str, Any]:
        action_id = f"act_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        args_json = json.dumps(arguments, ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_actions (id, session_id, tool_name, arguments, summary, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (action_id, session_id, tool_name, args_json, summary, now),
            )
        return {
            "id": action_id,
            "session_id": session_id,
            "tool_name": tool_name,
            "arguments": arguments,
            "summary": summary,
            "status": "pending",
            "result": None,
            "created_at": now,
            "resolved_at": None,
        }

    def get_action(self, action_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM pending_actions WHERE id = ?", (action_id,)).fetchone()
        return self._hydrate_action(row) if row else None

    def list_pending_actions(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if session_id:
                rows = conn.execute(
                    """
                    SELECT * FROM pending_actions
                    WHERE status = 'pending' AND session_id = ?
                    ORDER BY created_at ASC, rowid ASC
                    """,
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM pending_actions
                    WHERE status = 'pending'
                    ORDER BY created_at ASC, rowid ASC
                    """
                ).fetchall()
        return [self._hydrate_action(row) for row in rows]

    def resolve_action(
        self,
        action_id: str,
        status: str,
        result: Any = None,
    ) -> dict[str, Any] | None:
        now = _utc_now()
        result_json = json.dumps(result, ensure_ascii=False) if result is not None else None
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE pending_actions
                SET status = ?, result = ?, resolved_at = ?
                WHERE id = ?
                """,
                (status, result_json, now, action_id),
            )
            row = conn.execute("SELECT * FROM pending_actions WHERE id = ?", (action_id,)).fetchone()
        return self._hydrate_action(row) if row else None

    def count_pending_actions(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM pending_actions WHERE status = 'pending'"
            ).fetchone()
        return int(row["cnt"]) if row else 0

    # --- Kael (MUSE) Request Relay ---

    def create_kael_request(
        self,
        session_id: str,
        content: str,
        request_type: str = "consulta",
    ) -> dict[str, Any]:
        req_id = f"kreq_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        clean_type = (request_type or "consulta").strip().lower()[:32]
        clean_content = content.strip()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kael_requests (id, session_id, request_type, content, status, created_at)
                VALUES (?, ?, ?, ?, 'pending', ?)
                """,
                (req_id, session_id, clean_type, clean_content, now),
            )
        return {
            "id": req_id,
            "session_id": session_id,
            "request_type": clean_type,
            "content": clean_content,
            "status": "pending",
            "response": None,
            "created_at": now,
            "claimed_at": None,
            "responded_at": None,
        }

    def get_kael_request(self, request_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM kael_requests WHERE id = ?", (request_id,)).fetchone()
        return dict(row) if row else None

    def list_kael_requests(
        self,
        session_id: str | None = None,
        status: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 100)))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM kael_requests {where_sql} ORDER BY created_at DESC, rowid DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [dict(row) for row in rows]

    def claim_pending_kael_requests(
        self,
        limit: int = 10,
        claim: bool = True,
        reclaim_stale_minutes: int = 30,
    ) -> list[dict[str, Any]]:
        cap = max(1, min(int(limit or 10), 50))
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        with self._connect() as conn:
            if reclaim_stale_minutes and reclaim_stale_minutes > 0:
                cutoff = (now_dt - timedelta(minutes=int(reclaim_stale_minutes))).isoformat()
                conn.execute(
                    """
                    UPDATE kael_requests
                    SET status = 'pending', claimed_at = NULL
                    WHERE status = 'processing' AND claimed_at IS NOT NULL AND claimed_at < ?
                    """,
                    (cutoff,),
                )
            rows = conn.execute(
                """
                SELECT * FROM kael_requests
                WHERE status = 'pending'
                ORDER BY created_at ASC, rowid ASC
                LIMIT ?
                """,
                (cap,),
            ).fetchall()
            if not rows or not claim:
                return [dict(row) for row in rows]

            ids = [row["id"] for row in rows]
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"""
                UPDATE kael_requests
                SET status = 'processing', claimed_at = ?
                WHERE id IN ({placeholders}) AND status = 'pending'
                """,
                tuple([now, *ids]),
            )
            claimed_rows = conn.execute(
                f"""
                SELECT * FROM kael_requests
                WHERE id IN ({placeholders}) AND status = 'processing' AND claimed_at = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                tuple([*ids, now]),
            ).fetchall()
        return [dict(row) for row in claimed_rows]

    def submit_kael_response(
        self,
        request_id: str,
        response: str,
        status: str = "responded",
    ) -> dict[str, Any] | None:
        final_status = status if status in {"responded", "failed"} else "responded"
        now = _utc_now()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE kael_requests
                SET status = ?, response = ?, responded_at = ?
                WHERE id = ?
                """,
                (final_status, response, now, request_id),
            )
            if cursor.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM kael_requests WHERE id = ?", (request_id,)).fetchone()
        return dict(row) if row else None

    def count_active_kael_requests(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM kael_requests WHERE status IN ('pending', 'processing')"
            ).fetchone()
        return int(row["cnt"]) if row else 0


class SupabaseStorage:
    """Cloud persistence backed by Supabase PostgREST using server-side secret key."""

    backend = "supabase"

    def __init__(self, url: str, secret_key: str, timeout: float = 12.0) -> None:
        self.base_url = f"{url.rstrip('/')}/rest/v1"
        self.secret_key = secret_key
        self.timeout = timeout

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "apikey": self.secret_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        # Per Supabase docs, new opaque sb_secret_ keys are sent only in `apikey`;
        # legacy JWT service_role keys also pass `Authorization: Bearer <jwt>`.
        if not self.secret_key.startswith("sb_secret_"):
            headers["Authorization"] = f"Bearer {self.secret_key}"
        if extra:
            headers.update(extra)
        return headers

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.request(
                method=method,
                url=f"{self.base_url}/{path.lstrip('/')}",
                params=params,
                json=json_body,
                headers=self._headers(extra_headers),
            )
        if resp.status_code >= 400 and resp.status_code != 416:
            raise RuntimeError(f"Supabase REST ({resp.status_code}) em {path}: {resp.text[:300]}")
        return resp

    # --- Sessions ---

    def create_session(self, title: str = "Nova conversa", session_id: str | None = None) -> dict[str, Any]:
        sid = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        clean_title = (title or "Nova conversa").strip()[:80]
        resp = self._request(
            "POST",
            "sessions",
            params={"on_conflict": "id"},
            json_body={"id": sid, "title": clean_title, "created_at": now, "updated_at": now},
            extra_headers={"Prefer": "resolution=ignore-duplicates,return=representation"},
        )
        rows = resp.json() if resp.text.strip() else []
        if rows:
            return rows[0]
        existing = self.get_session(sid)
        if existing:
            return existing
        return {"id": sid, "title": clean_title, "created_at": now, "updated_at": now}

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        resp = self._request(
            "GET",
            "sessions",
            params={"id": f"eq.{session_id}", "select": "*", "limit": "1"},
        )
        rows = resp.json()
        return rows[0] if rows else None

    def ensure_session(self, session_id: str | None, title_hint: str = "Nova conversa") -> dict[str, Any]:
        if session_id:
            existing = self.get_session(session_id)
            if existing:
                return existing
            return self.create_session(title=title_hint, session_id=session_id)
        return self.create_session(title=title_hint)

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        cap = max(1, min(limit, 100))
        resp = self._request(
            "GET",
            "sessions",
            params={
                "select": "id,title,created_at,updated_at",
                "order": "updated_at.desc",
                "limit": str(cap),
            },
        )
        return resp.json()

    def update_session_title(self, session_id: str, title: str) -> None:
        clean_title = title.strip()[:80] or "Nova conversa"
        self._request(
            "PATCH",
            "sessions",
            params={"id": f"eq.{session_id}"},
            json_body={"title": clean_title, "updated_at": _utc_now()},
        )

    def delete_session(self, session_id: str) -> bool:
        resp = self._request(
            "DELETE",
            "sessions",
            params={"id": f"eq.{session_id}"},
            extra_headers={"Prefer": "return=representation"},
        )
        rows = resp.json() if resp.text.strip() else []
        return len(rows) > 0

    # --- Messages ---

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        tool_events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        payload = {
            "id": msg_id,
            "session_id": session_id,
            "role": role,
            "content": content,
            "tool_events": tool_events or [],
            "created_at": now,
        }
        resp = self._request(
            "POST",
            "messages",
            json_body=payload,
            extra_headers={"Prefer": "return=representation"},
        )
        self._request(
            "PATCH",
            "sessions",
            params={"id": f"eq.{session_id}"},
            json_body={"updated_at": now},
        )
        rows = resp.json() if resp.text.strip() else []
        return rows[0] if rows else payload

    def list_messages(self, session_id: str, limit: int = 100) -> list[dict[str, Any]]:
        cap = max(1, min(limit, 500))
        resp = self._request(
            "GET",
            "messages",
            params={
                "session_id": f"eq.{session_id}",
                "select": "*",
                "order": "created_at.asc",
                "limit": str(cap),
            },
        )
        rows = resp.json()
        for item in rows:
            if not isinstance(item.get("tool_events"), list):
                item["tool_events"] = []
        return rows

    # --- Memories ---

    def save_memory(self, content: str, category: str = "general") -> dict[str, Any]:
        mem_id = f"mem_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        payload = {
            "id": mem_id,
            "category": (category or "general").strip().lower()[:40],
            "content": content.strip(),
            "created_at": now,
        }
        resp = self._request(
            "POST",
            "memories",
            json_body=payload,
            extra_headers={"Prefer": "return=representation"},
        )
        rows = resp.json() if resp.text.strip() else []
        return rows[0] if rows else payload

    def list_memories(self, limit: int = 50) -> list[dict[str, Any]]:
        cap = max(1, min(limit, 200))
        resp = self._request(
            "GET",
            "memories",
            params={
                "select": "*",
                "order": "created_at.desc",
                "limit": str(cap),
            },
        )
        return resp.json()

    def search_memories(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        clean = _sanitize_search_term(query)
        if not clean:
            return self.list_memories(limit=limit)
        cap = max(1, min(limit, 100))
        resp = self._request(
            "GET",
            "memories",
            params={
                "select": "*",
                "or": f"(content.ilike.*{clean}*,category.ilike.*{clean}*)",
                "order": "created_at.desc",
                "limit": str(cap),
            },
        )
        return resp.json()

    def delete_memory(self, memory_id: str) -> bool:
        resp = self._request(
            "DELETE",
            "memories",
            params={"id": f"eq.{memory_id}"},
            extra_headers={"Prefer": "return=representation"},
        )
        rows = resp.json() if resp.text.strip() else []
        return len(rows) > 0

    def count_memories(self) -> int:
        resp = self._request(
            "GET",
            "memories",
            params={"select": "id"},
            extra_headers={"Prefer": "count=exact", "Range": "0-0"},
        )
        return _parse_content_range_total(resp.headers.get("content-range"))

    # --- Pending Actions ---

    def create_pending_action(
        self,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        summary: str,
    ) -> dict[str, Any]:
        action_id = f"act_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        payload = {
            "id": action_id,
            "session_id": session_id,
            "tool_name": tool_name,
            "arguments": arguments or {},
            "summary": summary,
            "status": "pending",
            "result": None,
            "created_at": now,
            "resolved_at": None,
        }
        resp = self._request(
            "POST",
            "pending_actions",
            json_body=payload,
            extra_headers={"Prefer": "return=representation"},
        )
        rows = resp.json() if resp.text.strip() else []
        return rows[0] if rows else payload

    def get_action(self, action_id: str) -> dict[str, Any] | None:
        resp = self._request(
            "GET",
            "pending_actions",
            params={"id": f"eq.{action_id}", "select": "*", "limit": "1"},
        )
        rows = resp.json()
        return rows[0] if rows else None

    def list_pending_actions(self, session_id: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "status": "eq.pending",
            "select": "*",
            "order": "created_at.asc",
        }
        if session_id:
            params["session_id"] = f"eq.{session_id}"
        resp = self._request("GET", "pending_actions", params=params)
        return resp.json()

    def resolve_action(
        self,
        action_id: str,
        status: str,
        result: Any = None,
    ) -> dict[str, Any] | None:
        resp = self._request(
            "PATCH",
            "pending_actions",
            params={"id": f"eq.{action_id}"},
            json_body={
                "status": status,
                "result": result,
                "resolved_at": _utc_now(),
            },
            extra_headers={"Prefer": "return=representation"},
        )
        rows = resp.json() if resp.text.strip() else []
        return rows[0] if rows else None

    def count_pending_actions(self) -> int:
        resp = self._request(
            "GET",
            "pending_actions",
            params={"status": "eq.pending", "select": "id"},
            extra_headers={"Prefer": "count=exact", "Range": "0-0"},
        )
        return _parse_content_range_total(resp.headers.get("content-range"))

    # --- Kael (MUSE) Request Relay ---

    def create_kael_request(
        self,
        session_id: str,
        content: str,
        request_type: str = "consulta",
    ) -> dict[str, Any]:
        req_id = f"kreq_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        payload = {
            "id": req_id,
            "session_id": session_id,
            "request_type": (request_type or "consulta").strip().lower()[:32],
            "content": content.strip(),
            "status": "pending",
            "response": None,
            "created_at": now,
            "claimed_at": None,
            "responded_at": None,
        }
        resp = self._request(
            "POST",
            "kael_requests",
            json_body=payload,
            extra_headers={"Prefer": "return=representation"},
        )
        rows = resp.json() if resp.text.strip() else []
        return rows[0] if rows else payload

    def get_kael_request(self, request_id: str) -> dict[str, Any] | None:
        resp = self._request(
            "GET",
            "kael_requests",
            params={"id": f"eq.{request_id}", "select": "*", "limit": "1"},
        )
        rows = resp.json()
        return rows[0] if rows else None

    def list_kael_requests(
        self,
        session_id: str | None = None,
        status: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "select": "*",
            "order": "created_at.desc",
            "limit": str(max(1, min(limit, 100))),
        }
        if session_id:
            params["session_id"] = f"eq.{session_id}"
        if status:
            params["status"] = f"eq.{status}"
        resp = self._request("GET", "kael_requests", params=params)
        return resp.json()

    def claim_pending_kael_requests(
        self,
        limit: int = 10,
        claim: bool = True,
        reclaim_stale_minutes: int = 30,
    ) -> list[dict[str, Any]]:
        cap = max(1, min(int(limit or 10), 50))
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()

        if reclaim_stale_minutes and reclaim_stale_minutes > 0:
            cutoff = (now_dt - timedelta(minutes=int(reclaim_stale_minutes))).isoformat()
            self._request(
                "PATCH",
                "kael_requests",
                params={"status": "eq.processing", "claimed_at": f"lt.{cutoff}"},
                json_body={"status": "pending", "claimed_at": None},
            )

        resp = self._request(
            "GET",
            "kael_requests",
            params={
                "status": "eq.pending",
                "select": "*",
                "order": "created_at.asc",
                "limit": str(cap),
            },
        )
        rows = resp.json()
        if not rows or not claim:
            return rows

        ids = [r["id"] for r in rows]
        patch_resp = self._request(
            "PATCH",
            "kael_requests",
            params={"id": f"in.({','.join(ids)})", "status": "eq.pending"},
            json_body={"status": "processing", "claimed_at": now},
            extra_headers={"Prefer": "return=representation"},
        )
        return patch_resp.json() if patch_resp.text.strip() else []

    def submit_kael_response(
        self,
        request_id: str,
        response: str,
        status: str = "responded",
    ) -> dict[str, Any] | None:
        final_status = status if status in {"responded", "failed"} else "responded"
        resp = self._request(
            "PATCH",
            "kael_requests",
            params={"id": f"eq.{request_id}"},
            json_body={
                "status": final_status,
                "response": response,
                "responded_at": _utc_now(),
            },
            extra_headers={"Prefer": "return=representation"},
        )
        rows = resp.json() if resp.text.strip() else []
        return rows[0] if rows else None

    def count_active_kael_requests(self) -> int:
        resp = self._request(
            "GET",
            "kael_requests",
            params={"status": "in.(pending,processing)", "select": "id"},
            extra_headers={"Prefer": "count=exact", "Range": "0-0"},
        )
        return _parse_content_range_total(resp.headers.get("content-range"))


# Backward-compatible alias
Storage = SQLiteStorage


def get_storage(settings: Settings) -> SQLiteStorage | SupabaseStorage:
    """Select Supabase cloud storage when configured, otherwise fall back to SQLite."""
    if settings.supabase_configured:
        return SupabaseStorage(
            url=settings.supabase_url,
            secret_key=settings.supabase_secret_key,
        )
    return SQLiteStorage(settings.db_path)
