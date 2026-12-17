import asyncio
import sys
import types
from pathlib import Path
from uuid import uuid4

import pytest

from all_rbook.core.config import Settings
from all_rbook.domain.schemas import Account, BrowserState, Platform
from all_rbook.platforms.browser import BrowserSessionManager


class FakePage:
    url = "about:blank"


class FakeContext:
    def __init__(self, *, pages=None):
        self.pages = list(pages or [])
        self.handlers = {}
        self.new_page_calls = 0

    def on(self, event, callback):
        self.handlers[event] = callback

    async def new_page(self):
        self.new_page_calls += 1
        await asyncio.sleep(0)
        page = FakePage()
        self.pages.append(page)
        return page

    def close_from_outside(self):
        callback = self.handlers.get("close")
        if callback:
            callback()


class FakeManager:
    def __init__(self, context):
        self.context = context
        self.entered = 0
        self.exited = 0

    async def __aenter__(self):
        self.entered += 1
        return self.context

    async def __aexit__(self, *_args):
        self.exited += 1


class FakeCamoufoxFactory:
    def __init__(self):
        self.created = []

    def __call__(self, **kwargs):
        context = FakeContext()
        manager = FakeManager(context)
        self.created.append((kwargs, manager, context))
        return manager


def install_fake_camoufox(monkeypatch):
    factory = FakeCamoufoxFactory()
    camoufox_module = types.ModuleType("camoufox")
    async_api_module = types.ModuleType("camoufox.async_api")
    async_api_module.AsyncCamoufox = factory
    camoufox_module.async_api = async_api_module
    monkeypatch.setitem(sys.modules, "camoufox", camoufox_module)
    monkeypatch.setitem(sys.modules, "camoufox.async_api", async_api_module)
    return factory


def make_account(platform=Platform.XIAOHONGSHU):
    now = "2026-12-17T00:00:00+00:00"
    return Account(
        id=uuid4(),
        platform=platform,
        name="test",
        enabled=True,
        created_at=now,
        updated_at=now,
    )


def make_manager(tmp_path: Path) -> BrowserSessionManager:
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "data" / "test.sqlite3",
        profile_dir=tmp_path / "profiles",
        media_dir=tmp_path / "media",
    )
    return BrowserSessionManager(settings)


@pytest.mark.asyncio
async def test_accounts_get_isolated_sessions_and_profiles(tmp_path, monkeypatch):
    factory = install_fake_camoufox(monkeypatch)
    browsers = make_manager(tmp_path)
    account_a = make_account()
    account_b = make_account()

    async with browsers.lease(account_a) as (session_a, page_a):
        assert session_a.context is not None
        assert page_a is session_a.context.pages[0]
    async with browsers.lease(account_b) as (session_b, page_b):
        assert session_b.context is not session_a.context
        assert page_b is session_b.context.pages[0]

    paths = [Path(options["user_data_dir"]) for options, _, _ in factory.created]
    assert len(set(paths)) == 2
    assert paths[0] != paths[1]
    assert browsers.state(account_a) is BrowserState.RUNNING
    assert browsers.state(account_b) is BrowserState.RUNNING


@pytest.mark.asyncio
async def test_lease_serializes_page_creation_and_close_waits_for_operation(
    tmp_path, monkeypatch
):
    factory = install_fake_camoufox(monkeypatch)
    browsers = make_manager(tmp_path)
    account = make_account()
    entered = asyncio.Event()
    release = asyncio.Event()
    close_started = asyncio.Event()

    async def use_browser():
        async with browsers.lease(account) as (session, page):
            entered.set()
            await release.wait()
        return session, page

    operation = asyncio.create_task(use_browser())
    await entered.wait()
    async def close_browser():
        close_started.set()
        await browsers.close(account)

    closing = asyncio.create_task(close_browser())
    await close_started.wait()
    await asyncio.sleep(0)
    assert not closing.done()
    assert browsers.state(account) is BrowserState.RUNNING

    release.set()
    leased_session, leased_page = await operation
    await closing
    assert leased_session is not None
    assert leased_page is not None
    assert leased_session.context.new_page_calls == 1
    assert browsers.state(account) is BrowserState.STOPPED
    assert factory.created[0][1].exited == 1


@pytest.mark.asyncio
async def test_closed_event_updates_state_and_reopens_context(tmp_path, monkeypatch):
    factory = install_fake_camoufox(monkeypatch)
    browsers = make_manager(tmp_path)
    account = make_account()
    session = await browsers.open(account)
    assert browsers.state(account) is BrowserState.RUNNING

    session.context.close_from_outside()
    assert session.closed is True
    assert browsers.state(account) is BrowserState.STOPPED

    reopened = await browsers.open(account)
    assert reopened is not session
    assert browsers.state(account) is BrowserState.RUNNING
    assert len(factory.created) == 2


@pytest.mark.asyncio
async def test_reset_removes_only_selected_account_profile(tmp_path, monkeypatch):
    install_fake_camoufox(monkeypatch)
    browsers = make_manager(tmp_path)
    account_a = make_account()
    account_b = make_account()
    await browsers.open(account_a)
    await browsers.open(account_b)
    path_a = browsers._profile_path(account_a)
    path_b = browsers._profile_path(account_b)
    path_a.mkdir(parents=True, exist_ok=True)
    path_b.mkdir(parents=True, exist_ok=True)
    (path_a / "session-cookie").write_text("secret")
    (path_b / "session-cookie").write_text("secret")

    assert await browsers.reset(account_a) is True
    assert not path_a.exists()
    assert path_b.exists()
    assert browsers.state(account_a) is BrowserState.STOPPED
    assert browsers.state(account_b) is BrowserState.RUNNING
    assert await browsers.reset(account_a) is False


@pytest.mark.asyncio
async def test_restart_waits_for_lease_and_page_for_creates_one_page(tmp_path, monkeypatch):
    factory = install_fake_camoufox(monkeypatch)
    browsers = make_manager(tmp_path)
    account = make_account()
    pages = await asyncio.gather(browsers.page_for(account), browsers.page_for(account))
    assert pages[0][0] is pages[1][0]
    assert pages[0][1] is pages[1][1]
    assert pages[0][0].context.new_page_calls == 1

    async with browsers.lease(account) as (old_session, _page):
        restarting = asyncio.create_task(browsers.restart(account))
        await asyncio.sleep(0)
        assert not restarting.done()
        assert factory.created[0][1].exited == 0
    new_session = await restarting
    assert new_session is not old_session
    assert factory.created[0][1].exited == 1
    assert len(new_session.context.pages) == 1


@pytest.mark.asyncio
async def test_close_all_waits_for_active_operations_and_prevents_reopening(
    tmp_path, monkeypatch
):
    from all_rbook.core.errors import ServiceError

    factory = install_fake_camoufox(monkeypatch)
    browsers = make_manager(tmp_path)
    account = make_account()
    async with browsers.lease(account):
        closing = asyncio.create_task(browsers.close_all())
        await asyncio.sleep(0)
        assert not closing.done()
    await closing
    assert browsers.state(account) is BrowserState.STOPPED
    assert factory.created[0][1].exited == 1
    with pytest.raises(ServiceError, match="shutting down"):
        await browsers.open(account)


@pytest.mark.asyncio
async def test_reset_does_not_remove_profile_if_browser_close_fails(tmp_path, monkeypatch):
    from all_rbook.core.errors import ServiceError

    install_fake_camoufox(monkeypatch)
    browsers = make_manager(tmp_path)
    account = make_account()
    session = await browsers.open(account)
    path = browsers._profile_path(account)
    (path / "session-cookie").write_text("secret")

    async def fail_close(*_args):
        raise RuntimeError("fake close failure")

    session.manager.__aexit__ = fail_close
    with pytest.raises(ServiceError, match="Could not close"):
        await browsers.reset(account)
    assert path.exists()
    assert browsers.state(account) is BrowserState.RUNNING
