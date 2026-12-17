from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from all_rbook.core.config import Settings
from all_rbook.core.errors import ServiceError
from all_rbook.db import store as store_module
from all_rbook.domain.schemas import AccountCreate, BrowserState, Platform
from all_rbook.platforms.adapters import RednoteAdapter
from all_rbook.services import runtime as runtime_module
from all_rbook.services.runtime import Runtime


@pytest.mark.parametrize(
    "message", ["安全验证", "验证码", "操作频繁", "暂时无法操作", "内容审核中"]
)
def test_platform_risk_scanner_covers_write_restrictions(message: str) -> None:
    assert RednoteAdapter._has_risk_warning(f"平台提示：{message}")


def make_runtime(tmp_path: Path, *, actions_per_minute: int = 6) -> Runtime:
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "test.sqlite3",
        profile_dir=tmp_path / "profiles",
        media_dir=tmp_path / "media",
        actions_per_minute=actions_per_minute,
        _env_file=None,
    )
    return Runtime(settings)


def fake_adapter(monkeypatch: pytest.MonkeyPatch, risk_state: str = "normal") -> SimpleNamespace:
    async def login(_page):
        return {}

    async def status(_page):
        return {"login_state": "logged_in", "risk_state": risk_state}

    adapter = SimpleNamespace(login=login, status=status)
    monkeypatch.setattr(runtime_module, "get_adapter", lambda _platform: adapter)
    return adapter


def install_fake_lease(runtime: Runtime, monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def fake_lease(_account):
        yield SimpleNamespace(), SimpleNamespace(url="https://example.test/")

    monkeypatch.setattr(runtime.browsers, "lease", fake_lease)


@pytest.mark.asyncio
@pytest.mark.parametrize("current", ["paused", "check_required"])
@pytest.mark.parametrize("refresh", ["login", "account_status"])
async def test_refresh_does_not_clear_sticky_risk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, current: str, refresh: str
) -> None:
    runtime = make_runtime(tmp_path)
    account = runtime.create_account(AccountCreate(platform=Platform.REDNOTE, name="test"))
    runtime.store.set_account_state(account.id, risk_state=current)
    fake_adapter(monkeypatch, "normal")
    install_fake_lease(runtime, monkeypatch)
    if refresh == "account_status":
        monkeypatch.setattr(runtime.browsers, "state", lambda _account: BrowserState.RUNNING)
        await runtime.account_status(account.id)
    else:
        await runtime.login(account.id)

    assert runtime.get_account(account.id).risk_state.value == current


@pytest.mark.asyncio
async def test_platform_check_warning_escalates_risk_on_status_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = make_runtime(tmp_path)
    account = runtime.create_account(AccountCreate(platform=Platform.REDNOTE, name="test"))
    fake_adapter(monkeypatch, "check_required")
    install_fake_lease(runtime, monkeypatch)
    monkeypatch.setattr(runtime.browsers, "state", lambda _account: BrowserState.RUNNING)

    status = await runtime.account_status(account.id)

    assert status["risk_state"] == "check_required"
    assert runtime.get_account(account.id).risk_state.value == "check_required"


@pytest.mark.asyncio
async def test_rate_limit_does_not_persist_as_sticky_risk_pause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = make_runtime(tmp_path)
    account = runtime.create_account(AccountCreate(platform=Platform.REDNOTE, name="test"))
    monkeypatch.setattr(runtime.store, "reserve_action", lambda *_args: False)

    with pytest.raises(ServiceError) as limited:
        await runtime.invoke(account.id, "note_like", "like_note", "note-1", active=True)

    assert limited.value.code == "RATE_LIMITED"
    assert runtime.get_account(account.id).risk_state.value == "normal"


@pytest.mark.asyncio
async def test_write_limit_recovers_after_rolling_window_expires(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = make_runtime(tmp_path, actions_per_minute=1)
    account = runtime.create_account(AccountCreate(platform=Platform.REDNOTE, name="test"))
    now = [datetime(2026, 1, 1, tzinfo=UTC)]
    monkeypatch.setattr(store_module, "_now", lambda: now[0])
    calls = 0

    async def like_note(_page, note_id, *, active):
        nonlocal calls
        calls += 1
        return {"note_id": note_id, "active": active}

    adapter = SimpleNamespace(like_note=like_note)
    monkeypatch.setattr(runtime_module, "get_adapter", lambda _platform: adapter)
    install_fake_lease(runtime, monkeypatch)

    await runtime.invoke(account.id, "note_like", "like_note", "note-1", active=True)
    with pytest.raises(ServiceError) as limited:
        await runtime.invoke(account.id, "note_like", "like_note", "note-1", active=True)
    assert limited.value.code == "RATE_LIMITED"
    assert calls == 1

    now[0] += timedelta(minutes=1, seconds=1)
    result = await runtime.invoke(account.id, "note_like", "like_note", "note-1", active=True)

    assert result.active is True
    assert calls == 2


@pytest.mark.asyncio
async def test_stopped_account_requires_manual_check_before_resume(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path)
    account = runtime.create_account(AccountCreate(platform=Platform.REDNOTE, name="test"))
    runtime.store.set_account_state(account.id, risk_state="paused")

    with pytest.raises(ServiceError) as unchecked:
        await runtime.resume_risk(account.id, checked=False)
    assert unchecked.value.code == "VALIDATION_ERROR"
    assert runtime.get_account(account.id).risk_state.value == "paused"

    result = await runtime.resume_risk(account.id, checked=True)
    assert result["risk_state"] == "normal"


@pytest.mark.asyncio
async def test_running_account_resumes_after_healthy_platform_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = make_runtime(tmp_path)
    account = runtime.create_account(AccountCreate(platform=Platform.REDNOTE, name="test"))
    runtime.store.set_account_state(account.id, risk_state="paused")
    fake_adapter(monkeypatch, "normal")
    install_fake_lease(runtime, monkeypatch)
    monkeypatch.setattr(runtime.browsers, "state", lambda _account: BrowserState.RUNNING)

    result = await runtime.resume_risk(account.id, checked=True)

    assert result["risk_state"] == "normal"


@pytest.mark.asyncio
async def test_running_account_requires_manual_check_before_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = make_runtime(tmp_path)
    account = runtime.create_account(AccountCreate(platform=Platform.REDNOTE, name="test"))
    runtime.store.set_account_state(account.id, risk_state="paused")
    fake_adapter(monkeypatch, "normal")
    install_fake_lease(runtime, monkeypatch)
    monkeypatch.setattr(runtime.browsers, "state", lambda _account: BrowserState.RUNNING)

    with pytest.raises(ServiceError) as unchecked:
        await runtime.resume_risk(account.id, checked=False)

    assert unchecked.value.code == "VALIDATION_ERROR"
    assert runtime.get_account(account.id).risk_state.value == "paused"


@pytest.mark.asyncio
async def test_running_risk_warning_cannot_be_resumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = make_runtime(tmp_path)
    account = runtime.create_account(AccountCreate(platform=Platform.REDNOTE, name="test"))
    runtime.store.set_account_state(account.id, risk_state="paused")
    fake_adapter(monkeypatch, "check_required")
    install_fake_lease(runtime, monkeypatch)
    monkeypatch.setattr(runtime.browsers, "state", lambda _account: BrowserState.RUNNING)

    with pytest.raises(ServiceError) as paused:
        await runtime.resume_risk(account.id, checked=True)

    assert paused.value.code == "RISK_PAUSED"
    assert runtime.get_account(account.id).risk_state.value == "check_required"
