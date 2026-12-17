from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from all_rbook.core.config import Settings
from all_rbook.core.errors import ServiceError
from all_rbook.domain.schemas import AccountCreate, Platform
from all_rbook.mcp.server import _error
from all_rbook.platforms.adapters import RednoteAdapter
from all_rbook.platforms.base import PlatformOperationError
from all_rbook.services import runtime as runtime_module
from all_rbook.services.runtime import WRITE_ACTIONS, Runtime


def test_write_interactions_are_rate_limited() -> None:
    assert {"follow_user", "like_comment"} <= WRITE_ACTIONS


def test_remote_listener_requires_api_token() -> None:
    with pytest.raises(ValidationError, match="ALL_RBOOK_API_TOKEN is required"):
        Settings(host="0.0.0.0", _env_file=None)

    settings = Settings(host="0.0.0.0", api_token="local-secret", _env_file=None)
    assert settings.api_token == "local-secret"


def test_mcp_maps_bad_identifiers_to_validation_error() -> None:
    result = _error(ValueError("invalid account id"))
    assert result["ok"] is False
    assert result["error"] == {
        "code": "VALIDATION_ERROR",
        "message": "invalid account id",
        "retryable": False,
    }


def test_note_url_rejects_non_platform_and_malformed_hosts() -> None:
    adapter = RednoteAdapter()
    with pytest.raises(PlatformOperationError) as external:
        adapter._note_url("https://evil.example/explore/note-1")
    assert external.value.code == "VALIDATION_ERROR"

    with pytest.raises(PlatformOperationError) as malformed:
        adapter._note_url("https://www.rednote.com:bad/explore/note-1")
    assert malformed.value.code == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_navigation_rejects_external_redirect() -> None:
    adapter = RednoteAdapter()

    class RedirectPage:
        url = "about:blank"

        async def goto(self, *_args, **_kwargs):
            self.url = "https://evil.example/login"

    with pytest.raises(PlatformOperationError) as redirect:
        await adapter._goto(RedirectPage(), adapter._url("/explore"))
    assert redirect.value.code == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_duplicate_comment_is_blocked_and_force_is_explicit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "test.sqlite3",
        profile_dir=tmp_path / "profiles",
        media_dir=tmp_path / "media",
        _env_file=None,
    )
    runtime = Runtime(settings)
    account = runtime.create_account(
        AccountCreate(platform=Platform.REDNOTE, name="test account")
    )
    runtime.add_comment_history(account.id, "note-123", "已有评论")

    with pytest.raises(ServiceError) as duplicate:
        await runtime.invoke(account.id, "comment_create", "comment", "note-123", "again")
    assert duplicate.value.code == "DUPLICATE_COMMENT"

    adapter = RednoteAdapter()

    async def comment(_page, note_id, content):
        return {"submitted": True, "note_id": note_id, "content": content}

    monkeypatch.setattr(adapter, "comment", comment)
    monkeypatch.setattr(runtime_module, "get_adapter", lambda _platform: adapter)

    @asynccontextmanager
    async def fake_lease(_account):
        yield SimpleNamespace(), SimpleNamespace()

    monkeypatch.setattr(runtime.browsers, "lease", fake_lease)
    result = await runtime.invoke(
        account.id, "comment_create", "comment", "note-123", "again", force=True
    )
    assert result.submitted is True
    assert len(runtime.comment_history(account.id, "note-123")) == 2
