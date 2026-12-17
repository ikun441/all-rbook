from pathlib import Path

from fastapi.testclient import TestClient

from all_rbook.core.config import Settings
from all_rbook.main import create_app


def make_app(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "test.sqlite3",
        profile_dir=tmp_path / "profiles",
        media_dir=tmp_path / "media",
        allowed_hosts=["testserver"],
        host="127.0.0.1",
    )
    return create_app(settings)


def test_account_crud_uses_shared_response_envelope(tmp_path: Path) -> None:
    with TestClient(make_app(tmp_path)) as client:
        created = client.post(
            "/api/v1/accounts",
            json={"platform": "xiaohongshu", "name": "主账号", "enabled": True},
        )
        assert created.status_code == 201
        body = created.json()
        assert body["ok"] is True
        assert body["error"] is None
        account = body["data"]
        assert account["platform"] == "xiaohongshu"
        assert account["browser_state"] == "stopped"

        listed = client.get("/api/v1/accounts")
        assert listed.json()["data"] == [account]

        updated = client.patch(
            f"/api/v1/accounts/{account['id']}", json={"enabled": False, "name": "已停用"}
        )
        assert updated.json()["data"]["enabled"] is False
        assert updated.json()["data"]["name"] == "已停用"

        deleted = client.delete(f"/api/v1/accounts/{account['id']}")
        assert deleted.json()["data"]["deleted"] is True
        assert client.get("/api/v1/accounts").json()["data"] == []


def test_errors_use_the_same_envelope(tmp_path: Path) -> None:
    with TestClient(make_app(tmp_path)) as client:
        response = client.get("/api/v1/accounts/00000000-0000-0000-0000-000000000000/status")
        assert response.status_code == 404
        body = response.json()
        assert body["ok"] is False
        assert body["data"] is None
        assert body["error"]["code"] == "ACCOUNT_NOT_FOUND"
        assert body["meta"]["request_id"]


def test_mcp_is_mounted_at_canonical_endpoint_and_lists_tools(tmp_path: Path) -> None:
    with TestClient(make_app(tmp_path)) as client:
        initialize = client.post(
            "/mcp",
            headers={"accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "all-rbook-test", "version": "0.1.0"},
                },
            },
        )
        assert initialize.status_code == 200, initialize.text
        session_id = initialize.headers.get("mcp-session-id")
        assert session_id
        headers = {
            "accept": "application/json, text/event-stream",
            "mcp-session-id": session_id,
        }
        ready = client.post(
            "/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert ready.status_code in {200, 202}, ready.text
        tools = client.post(
            "/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        assert tools.status_code == 200, tools.text
        assert "account_list" in tools.text
        assert "comment_reply" in tools.text
        assert "note_publish" in tools.text
        assert "account_browser_close" in tools.text
        assert "comment_history" in tools.text
        assert "user_follow" in tools.text
        assert "risk_resume" in tools.text




def test_reaction_endpoint_sets_explicit_state_and_includes_platform_meta(
    tmp_path: Path, monkeypatch
) -> None:
    with TestClient(make_app(tmp_path)) as client:
        account_response = client.post(
            "/api/v1/accounts",
            json={"platform": "rednote", "name": "REDnote"},
        )
        account_id = account_response.json()["data"]["id"]
        recorded: dict[str, object] = {}

        async def fake_invoke(account_id, action, method, *args, **kwargs):
            recorded.update(action=action, method=method, args=args, kwargs=kwargs)
            return {"active": kwargs["active"]}

        monkeypatch.setattr(client.app.state.runtime, "invoke", fake_invoke)
        response = client.post(
            "/api/v1/notes/note-1/like",
            json={"account_id": account_id, "active": False},
        )

        assert response.status_code == 200
        assert response.json()["data"]["active"] is False
        assert response.json()["meta"]["platform"] == "rednote"
        assert recorded["action"] == "note_like"
        assert recorded["kwargs"]["active"] is False


def test_account_delete_response_includes_platform_meta(tmp_path: Path) -> None:
    with TestClient(make_app(tmp_path)) as client:
        account_id = client.post(
            "/api/v1/accounts", json={"platform": "rednote", "name": "REDnote"}
        ).json()["data"]["id"]
        response = client.delete(f"/api/v1/accounts/{account_id}")
        assert response.status_code == 200
        assert response.json()["meta"]["platform"] == "rednote"


def test_risk_resume_requires_manual_confirmation_and_uses_envelope(tmp_path: Path) -> None:
    with TestClient(make_app(tmp_path)) as client:
        account_id = client.post(
            "/api/v1/accounts", json={"platform": "rednote", "name": "REDnote"}
        ).json()["data"]["id"]
        runtime = client.app.state.runtime
        runtime.store.set_account_state(account_id, risk_state="paused")

        unchecked = client.post(
            f"/api/v1/risk/{account_id}/resume", json={"checked": False}
        )
        assert unchecked.status_code == 422
        assert unchecked.json()["error"]["code"] == "VALIDATION_ERROR"

        resumed = client.post(
            f"/api/v1/risk/{account_id}/resume", json={"checked": True}
        )
        assert resumed.status_code == 200
        assert resumed.json()["ok"] is True
        assert resumed.json()["data"]["risk_state"] == "normal"
        assert resumed.json()["meta"]["platform"] == "rednote"
