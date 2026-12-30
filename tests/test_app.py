"""Automated test suite for FOFA v0.2 backend and SupabaseStorage."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.storage import SupabaseStorage


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_fofa.db"
    monkeypatch.setenv("FOFA_DB_PATH", str(db_file))
    monkeypatch.delenv("JARVIS_DB_PATH", raising=False)
    monkeypatch.delenv("FOFA_NAME", raising=False)
    monkeypatch.delenv("JARVIS_NAME", raising=False)
    monkeypatch.delenv("FOFA_ACCESS_KEY", raising=False)
    monkeypatch.delenv("JARVIS_ACCESS_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("VERCEL_TOKEN", raising=False)
    monkeypatch.delenv("EMAIL_ADDRESS", raising=False)
    monkeypatch.delenv("EMAIL_PASSWORD", raising=False)
    monkeypatch.delenv("MUSE_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("MUSE_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("FOFA_MCP_TOKEN", raising=False)
    monkeypatch.delenv("MCP_BEARER_TOKEN", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    return db_file


def test_health_and_status_open(isolated_env: Path) -> None:
    client = TestClient(app)
    health = client.get("/api/health")
    assert health.status_code == 200
    h = health.json()
    assert h["status"] == "ok"
    assert h["app"] == "fofa"
    assert h["name"] == "FOFA"
    assert h["storage"] == "sqlite"

    st = client.get("/api/status")
    assert st.status_code == 200
    data = st.json()
    assert data["name"] == "FOFA"
    assert data["auth_enabled"] is False
    assert data["storage"]["backend"] == "sqlite"
    assert data["llm"]["configured"] is False
    assert data["tools_count"] == 17


def test_status_protected_with_fofa_and_legacy_access_key(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FOFA_ACCESS_KEY", "segredo-super-forte")
    client = TestClient(app)

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"X-Fofa-Key": "errada"}).status_code == 401
    assert client.get("/api/status", headers={"X-Fofa-Key": "segredo-super-forte"}).status_code == 200
    assert client.get("/api/status", headers={"X-Jarvis-Key": "segredo-super-forte"}).status_code == 200
    assert (
        client.get("/api/status", headers={"Authorization": "Bearer segredo-super-forte"}).status_code
        == 200
    )

    monkeypatch.delenv("FOFA_ACCESS_KEY", raising=False)
    monkeypatch.setenv("JARVIS_ACCESS_KEY", "legado-123")
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"X-Fofa-Key": "legado-123"}).status_code == 200


def test_chat_diagnostic_mode_and_slash_shortcuts(isolated_env: Path) -> None:
    client = TestClient(app)

    r1 = client.post("/api/chat", json={"message": "Olá FOFA"})
    assert r1.status_code == 200
    d1 = r1.json()
    assert "modo de diagnóstico" in d1["reply"]
    session_id = d1["session_id"]

    r2 = client.post("/api/chat", json={"session_id": session_id, "message": "/status"})
    assert r2.status_code == 200
    assert "Status — FOFA" in r2.json()["reply"]
    assert "sqlite" in r2.json()["reply"]

    r3 = client.post("/api/chat", json={"session_id": session_id, "message": "/memoria Gosto de café preto"})
    assert r3.status_code == 200
    assert "Memória salva" in r3.json()["reply"]

    mems = client.get("/api/memories").json()["memories"]
    assert len(mems) == 1
    assert "café preto" in mems[0]["content"]

    hist = client.get(f"/api/sessions/{session_id}/messages").json()["messages"]
    assert len(hist) == 6


def test_llm_read_tool_and_write_approval_flow(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    monkeypatch.setenv("GITHUB_TOKEN", "fake-gh-token")
    monkeypatch.setenv("EMAIL_ADDRESS", "fofa@example.com")
    monkeypatch.setenv("EMAIL_PASSWORD", "app-pass")

    call_state = {"round": 0}
    smtp_sent: list[dict[str, Any]] = []

    class FakeResponse:
        def __init__(self, status_code: int, payload: Any) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> Any:
            return self._payload

    async def fake_post(self: httpx.AsyncClient, url: str, **kwargs: Any) -> FakeResponse:
        if "generativelanguage.googleapis.com" in str(url):
            assert kwargs.get("headers", {}).get("x-goog-api-key") == "fake-gemini-key"
            assert "key" not in (kwargs.get("params") or {})
            call_state["round"] += 1
            if call_state["round"] == 1:
                return FakeResponse(
                    200,
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "functionCall": {
                                                "name": "github_list_repos",
                                                "args": {"limit": 2},
                                            }
                                        },
                                        {
                                            "functionCall": {
                                                "name": "memory_save",
                                                "args": {"content": "Repo principal é fofa", "category": "projeto"},
                                            }
                                        },
                                    ]
                                }
                            }
                        ]
                    },
                )
            if call_state["round"] == 2:
                return FakeResponse(
                    200,
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "functionCall": {
                                                "name": "email_send",
                                                "args": {
                                                    "to": "destino@example.com",
                                                    "subject": "Status do projeto",
                                                    "body": "Tudo pronto.",
                                                },
                                            }
                                        }
                                    ]
                                }
                            }
                        ]
                    },
                )
            return FakeResponse(
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": "Encontrei o repositório fofa e deixei o envio do e-mail aguardando sua aprovação."
                                    }
                                ]
                            }
                        }
                    ]
                },
            )
        raise AssertionError(f"Unexpected POST url: {url}")

    async def fake_get(self: httpx.AsyncClient, url: str, **kwargs: Any) -> FakeResponse:
        if "api.github.com/user/repos" in str(url):
            return FakeResponse(
                200,
                [
                    {
                        "name": "fofa",
                        "full_name": "user/fofa",
                        "private": True,
                        "description": "Assistente pessoal FOFA",
                        "html_url": "https://github.com/user/fofa",
                        "updated_at": "2026-12-30T10:00:00Z",
                        "open_issues_count": 1,
                        "default_branch": "main",
                    }
                ],
            )
        raise AssertionError(f"Unexpected GET url: {url}")

    def fake_smtp_send(settings: Any, to: str, subject: str, body: str) -> dict[str, Any]:
        smtp_sent.append({"to": to, "subject": subject, "body": body})
        return {"sent": True, "to": to, "subject": subject}

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setattr("app.tools.email_tool._smtp_send_sync", fake_smtp_send)

    client = TestClient(app)
    resp = client.post("/api/chat", json={"message": "Veja meus repos e envie um email"})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["pending_actions"]) == 1
    assert data["pending_actions"][0]["tool_name"] == "email_send"
    assert len(smtp_sent) == 0

    action_id = data["pending_actions"][0]["id"]
    approved = client.post(f"/api/actions/{action_id}/approve")
    assert approved.status_code == 200
    assert approved.json()["action"]["status"] == "approved"
    assert len(smtp_sent) == 1
    assert smtp_sent[0]["to"] == "destino@example.com"

    mems = client.get("/api/memories").json()["memories"]
    assert any("fofa" in m["content"] for m in mems)


def test_action_reject_flow(isolated_env: Path) -> None:
    from app.storage import SQLiteStorage

    storage = SQLiteStorage(isolated_env)
    session = storage.create_session("Teste rejeição")
    action = storage.create_pending_action(
        session_id=session["id"],
        tool_name="email_send",
        arguments={"to": "a@b.com", "subject": "Oi", "body": "Teste"},
        summary="Enviar e-mail teste",
    )
    client = TestClient(app)
    res = client.post(f"/api/actions/{action['id']}/reject")
    assert res.status_code == 200
    assert res.json()["action"]["status"] == "rejected"
    assert client.post(f"/api/actions/{action['id']}/reject").status_code == 409


def test_vercel_list_deployments_and_muse_webhook(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VERCEL_TOKEN", "fake-vercel-token")

    class FakeResponse:
        def __init__(self, status_code: int, payload: Any) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> Any:
            return self._payload

    async def fake_get(self: httpx.AsyncClient, url: str, **kwargs: Any) -> FakeResponse:
        if "api.vercel.com/v6/deployments" in str(url):
            return FakeResponse(
                200,
                {
                    "deployments": [
                        {
                            "uid": "dpl_123",
                            "name": "fofa-web",
                            "url": "fofa-web.vercel.app",
                            "readyState": "READY",
                            "target": "production",
                            "created": 1767090000000,
                            "meta": {"githubCommitMessage": "feat: fofa supabase", "githubCommitRef": "main"},
                        }
                    ]
                },
            )
        raise AssertionError(f"Unexpected GET url: {url}")

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    client = TestClient(app)

    v_res = client.post("/api/chat", json={"message": "/vercel"})
    assert v_res.status_code == 200
    assert "fofa-web" in v_res.json()["reply"]
    assert "READY" in v_res.json()["reply"]

    m503 = client.post("/api/integrations/muse/webhook", json={"sender": "5511999999999", "text": "/status"})
    assert m503.status_code == 503

    monkeypatch.setenv("MUSE_WEBHOOK_SECRET", "muse-secret-123")
    m401 = client.post(
        "/api/integrations/muse/webhook",
        headers={"X-Muse-Secret": "wrong"},
        json={"sender": "5511999999999", "text": "/status"},
    )
    assert m401.status_code == 401

    m200 = client.post(
        "/api/integrations/muse/webhook",
        headers={"X-Muse-Secret": "muse-secret-123"},
        json={"sender": "5511999999999", "text": "/status"},
    )
    assert m200.status_code == 200
    assert m200.json()["session_id"] == "muse:5511999999999"
    assert "Status — FOFA" in m200.json()["reply"]


def test_supabase_storage_headers_crud_and_status(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    class FakeSyncResp:
        def __init__(self, status_code: int, payload: Any, headers: dict[str, str] | None = None) -> None:
            self.status_code = status_code
            self._payload = payload
            self.headers = headers or {}
            self.text = "[]" if payload == [] else "ok"

        def json(self) -> Any:
            return self._payload

    orig_request = httpx.Client.request

    def fake_request(self: httpx.Client, method: str, url: str, **kwargs: Any) -> Any:
        url_str = str(url)
        if "supabase.co/rest/v1/" not in url_str:
            return orig_request(self, method, url, **kwargs)
        calls.append({"method": method, "url": url_str, "kwargs": kwargs})
        if method == "POST" and url_str.endswith("/sessions"):
            body = kwargs["json"]
            return FakeSyncResp(201, [body])
        if method == "POST" and url_str.endswith("/messages"):
            return FakeSyncResp(201, [kwargs["json"]])
        if method == "PATCH" and url_str.endswith("/sessions"):
            return FakeSyncResp(204, [])
        if method == "GET" and url_str.endswith("/messages"):
            return FakeSyncResp(
                200,
                [{"id": "msg_1", "session_id": "s1", "role": "user", "content": "Oi", "tool_events": []}],
            )
        if method == "POST" and url_str.endswith("/memories"):
            return FakeSyncResp(201, [kwargs["json"]])
        if method == "GET" and url_str.endswith("/memories"):
            params = kwargs.get("params") or {}
            if params.get("select") == "id":
                return FakeSyncResp(200, [{"id": "mem_1"}], headers={"content-range": "0-0/3"})
            return FakeSyncResp(200, [{"id": "mem_1", "category": "pref", "content": "Voz feminina"}])
        if method == "POST" and url_str.endswith("/pending_actions"):
            return FakeSyncResp(201, [kwargs["json"]])
        if method == "PATCH" and url_str.endswith("/pending_actions"):
            return FakeSyncResp(200, [{"id": "act_1", "status": "approved", "result": {"ok": True}}])
        if method == "GET" and url_str.endswith("/pending_actions"):
            return FakeSyncResp(200, [], headers={"content-range": "*/0"})
        if method == "GET" and url_str.endswith("/kael_requests"):
            params = kwargs.get("params") or {}
            if params.get("select") == "id":
                return FakeSyncResp(200, [], headers={"content-range": "*/0"})
            return FakeSyncResp(200, [{"id": "kreq_1", "session_id": "s1", "request_type": "consulta", "content": "Oi", "status": "pending"}])
        if method == "POST" and url_str.endswith("/kael_requests"):
            return FakeSyncResp(201, [kwargs["json"]])
        if method == "PATCH" and url_str.endswith("/kael_requests"):
            body = kwargs.get("json") or {}
            if body.get("status") == "processing":
                assert kwargs.get("params", {}).get("status") == "eq.pending"
                return FakeSyncResp(200, [{"id": "kreq_1", "status": "processing"}])
            return FakeSyncResp(200, [{"id": "kreq_1", "status": body.get("status", "responded"), "response": body.get("response")}])
        raise AssertionError(f"Unexpected Supabase request: {method} {url_str}")

    monkeypatch.setattr(httpx.Client, "request", fake_request)

    # New opaque sb_secret_ key must NOT include Authorization Bearer header
    sb = SupabaseStorage("https://tkggfnvmtxcqpjxidcwm.supabase.co", "sb_secret_test_key")
    sess = sb.create_session("Conversa teste", session_id="s1")
    assert sess["id"] == "s1"
    assert calls[0]["kwargs"]["headers"]["apikey"] == "sb_secret_test_key"
    assert "Authorization" not in calls[0]["kwargs"]["headers"]

    msg = sb.add_message("s1", "user", "Oi")
    assert msg["content"] == "Oi"
    assert len(sb.list_messages("s1")) == 1

    sb.save_memory("Voz feminina", category="pref")
    found = sb.search_memories("feminina,()*")
    assert len(found) == 1
    assert sb.count_memories() == 3

    act = sb.create_pending_action("s1", "email_send", {"to": "x@y.com"}, "Enviar email")
    resolved = sb.resolve_action(act["id"], "approved", {"ok": True})
    assert resolved is not None and resolved["status"] == "approved"

    # Legacy JWT service_role key MUST include Authorization Bearer header
    sb_legacy = SupabaseStorage("https://tkggfnvmtxcqpjxidcwm.supabase.co", "eyJ.legacy.jwt")
    sb_legacy.count_pending_actions()
    last_headers = calls[-1]["kwargs"]["headers"]
    assert last_headers["apikey"] == "eyJ.legacy.jwt"
    assert last_headers["Authorization"] == "Bearer eyJ.legacy.jwt"

    # /api/status switches cleanly to supabase backend when configured
    monkeypatch.setenv("SUPABASE_URL", "https://tkggfnvmtxcqpjxidcwm.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test_key")
    client = TestClient(app)
    st = client.get("/api/status").json()
    assert st["storage"]["backend"] == "supabase"
    assert st["storage"]["supabase_configured"] is True
    assert st["memory_count"] == 3
    assert st["pending_actions_count"] == 0


def test_mcp_server_auth_protocol_and_tools(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)

    # Unconfigured token returns 503
    r503 = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r503.status_code == 503

    monkeypatch.setenv("FOFA_MCP_TOKEN", "fofa_mcp_test_secret")

    # GET /mcp returns 405 Method Not Allowed
    assert client.get("/mcp").status_code == 405

    # Missing or invalid Bearer token returns 401 with WWW-Authenticate
    r401_missing = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r401_missing.status_code == 401
    assert "Bearer" in r401_missing.headers.get("WWW-Authenticate", "")

    r401_wrong = client.post(
        "/mcp",
        headers={"Authorization": "Bearer wrong-token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
    )
    assert r401_wrong.status_code == 401

    auth_headers = {"Authorization": "Bearer fofa_mcp_test_secret"}

    # Negotiate every supported protocol version
    for ver in ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"):
        init_res = client.post(
            "/mcp",
            headers=auth_headers,
            json={
                "jsonrpc": "2.0",
                "id": f"init-{ver}",
                "method": "initialize",
                "params": {"protocolVersion": ver, "capabilities": {}, "clientInfo": {"name": "kael"}},
            },
        )
        assert init_res.status_code == 200
        payload = init_res.json()
        assert payload["result"]["protocolVersion"] == ver
        assert payload["result"]["capabilities"] == {"tools": {}}
        assert payload["result"]["serverInfo"]["name"] == "fofa-mcp"

    # Notification returns 202 with empty body
    notif = client.post(
        "/mcp",
        headers=auth_headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert notif.status_code == 202

    # Ping
    ping = client.post(
        "/mcp",
        headers=auth_headers,
        json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
    )
    assert ping.status_code == 200
    assert ping.json()["result"] == {}

    # tools/list returns 20 tools with name, description, inputSchema
    tools_res = client.post(
        "/mcp",
        headers=auth_headers,
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
    )
    assert tools_res.status_code == 200
    tools = tools_res.json()["result"]["tools"]
    assert len(tools) == 20
    for tool in tools:
        assert "name" in tool and "description" in tool and "inputSchema" in tool

    # tools/call fofa_status
    st_call = client.post(
        "/mcp",
        headers=auth_headers,
        json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "fofa_status", "arguments": {}}},
    )
    assert st_call.status_code == 200
    assert st_call.json()["result"]["isError"] is False
    assert "FOFA" in st_call.json()["result"]["content"][0]["text"]

    # tools/call fofa_memory_save + fofa_memory_search
    save_call = client.post(
        "/mcp",
        headers=auth_headers,
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "fofa_memory_save",
                "arguments": {"content": "Kael conectado via MCP", "category": "integracao"},
            },
        },
    )
    assert save_call.status_code == 200
    assert save_call.json()["result"]["isError"] is False

    search_call = client.post(
        "/mcp",
        headers=auth_headers,
        json={
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "fofa_memory_search", "arguments": {"query": "Kael"}},
        },
    )
    assert search_call.status_code == 200
    assert "Kael conectado via MCP" in search_call.json()["result"]["content"][0]["text"]

    # tools/call fofa_email_request_send queues pending action and MUST NOT invoke SMTP
    smtp_called = False

    def fail_smtp(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal smtp_called
        smtp_called = True
        return {"sent": True}

    monkeypatch.setattr("app.tools.email_tool._smtp_send_sync", fail_smtp)

    email_req = client.post(
        "/mcp",
        headers=auth_headers,
        json={
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "fofa_email_request_send",
                "arguments": {"to": "destino@example.com", "subject": "Oi", "body": "Via Kael"},
            },
        },
    )
    assert email_req.status_code == 200
    assert smtp_called is False
    assert "awaiting_user_approval" in email_req.json()["result"]["content"][0]["text"]

    pending = client.get("/api/actions/pending").json()["actions"]
    assert len(pending) == 1
    assert pending[0]["tool_name"] == "email_send"
    assert pending[0]["summary"].startswith("[Via MUSE/Kael]")


def test_kael_request_relay_sqlite_and_mcp(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FOFA_MCP_TOKEN", "fofa_mcp_relay_secret")
    auth_headers = {"Authorization": "Bearer fofa_mcp_relay_secret"}
    client = TestClient(app)

    # 1. User delegates a task via /kael shortcut
    chat_res = client.post("/api/chat", json={"message": "/kael Verificar meus últimos e-mails"})
    assert chat_res.status_code == 200
    c_data = chat_res.json()
    session_id = c_data["session_id"]
    assert len(c_data["kael_requests"]) == 1
    req = c_data["kael_requests"][0]
    req_id = req["id"]
    assert req["status"] == "pending"

    # 2. Kael polls pending requests -> claims and marks processing
    claim1 = client.post(
        "/mcp",
        headers=auth_headers,
        json={
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "fofa_kael_pending_requests", "arguments": {"limit": 5}},
        },
    )
    assert claim1.status_code == 200
    assert claim1.json()["result"]["isError"] is False
    import json as _json
    p1 = _json.loads(claim1.json()["result"]["content"][0]["text"])
    assert p1["count"] == 1
    assert p1["requests"][0]["id"] == req_id
    assert p1["requests"][0]["status"] == "processing"

    # 3. Second poll must NOT pick up the same request again
    claim2 = client.post(
        "/mcp",
        headers=auth_headers,
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "fofa_kael_pending_requests", "arguments": {"limit": 5}},
        },
    )
    p2 = _json.loads(claim2.json()["result"]["content"][0]["text"])
    assert p2["count"] == 0

    # 4. Kael submits final response
    sub = client.post(
        "/mcp",
        headers=auth_headers,
        json={
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "fofa_kael_submit_response",
                "arguments": {"id": req_id, "response": "Você recebeu 2 e-mails importantes hoje."},
            },
        },
    )
    assert sub.status_code == 200
    assert sub.json()["result"]["isError"] is False

    # 5. REST endpoint reports responded and chat history contains Kael's reply
    get_req = client.get(f"/api/kael/requests/{req_id}")
    assert get_req.status_code == 200
    assert get_req.json()["request"]["status"] == "responded"
    assert "2 e-mails importantes" in get_req.json()["request"]["response"]

    msgs = client.get(f"/api/sessions/{session_id}/messages").json()["messages"]
    assert any("Resposta do Kael (MUSE)" in m["content"] for m in msgs)


def test_supabase_kael_requests_claim_guard(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    class FakeSyncResp:
        def __init__(self, status_code: int, payload: Any) -> None:
            self.status_code = status_code
            self._payload = payload
            self.headers: dict[str, str] = {}
            self.text = "[]" if payload == [] else "ok"

        def json(self) -> Any:
            return self._payload

    def fake_request(self: httpx.Client, method: str, url: str, **kwargs: Any) -> FakeSyncResp:
        calls.append({"method": method, "url": str(url), "kwargs": kwargs})
        if method == "POST":
            return FakeSyncResp(201, [kwargs["json"]])
        if method == "GET":
            return FakeSyncResp(
                200,
                [{"id": "kreq_abc", "session_id": "s1", "request_type": "consulta", "content": "oi", "status": "pending"}],
            )
        if method == "PATCH":
            body = kwargs.get("json") or {}
            if body.get("status") == "processing":
                assert kwargs.get("params", {}).get("status") == "eq.pending"
                return FakeSyncResp(200, [{"id": "kreq_abc", "status": "processing"}])
            if body.get("status") == "pending":
                return FakeSyncResp(200, [])
            return FakeSyncResp(200, [{"id": "kreq_abc", "status": "responded", "response": "Feito"}])
        raise AssertionError(f"Unexpected {method} {url}")

    monkeypatch.setattr(httpx.Client, "request", fake_request)
    sb = SupabaseStorage("https://tkggfnvmtxcqpjxidcwm.supabase.co", "sb_secret_test")
    created = sb.create_kael_request("s1", "oi", "consulta")
    assert created["status"] == "pending"

    claimed = sb.claim_pending_kael_requests(limit=5, claim=True)
    assert len(claimed) == 1 and claimed[0]["status"] == "processing"

    done = sb.submit_kael_response("kreq_abc", "Feito", "responded")
    assert done is not None and done["status"] == "responded"
