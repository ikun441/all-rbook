import asyncio
import logging
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from all_rbook.core.config import Settings
from all_rbook.core.errors import ServiceError
from all_rbook.domain.schemas import Account, BrowserState

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class BrowserSession:
    manager: Any
    context: Any
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    closed: bool = False

    @property
    def page(self) -> Any:
        if self.closed:
            return None
        pages = self.context.pages
        return pages[0] if pages else None


class BrowserSessionManager:
    """One persistent Camoufox context/profile per platform account."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._sessions: dict[tuple[str, UUID], BrowserSession] = {}
        # Lifecycle locks serialize open, leases, close, restart, and reset for each account.
        self._locks: dict[tuple[str, UUID], asyncio.Lock] = {}
        self._shutting_down = False

    def _key(self, account: Account) -> tuple[str, UUID]:
        return account.platform.value, account.id

    def _profile_path(self, account: Account) -> Path:
        safe_key = f"{account.platform.value}_{account.id.hex}"
        return self.settings.profile_dir.expanduser().resolve() / safe_key

    def _lifecycle_lock(self, account: Account) -> asyncio.Lock:
        return self._locks.setdefault(self._key(account), asyncio.Lock())

    def _watch_close(self, key: tuple[str, UUID], session: BrowserSession) -> None:
        def mark_closed(*_args: Any) -> None:
            session.closed = True

        try:
            session.context.on("close", mark_closed)
        except (AttributeError, TypeError):
            # Keep compatibility with simple context wrappers that do not expose events.
            pass

    async def _open_locked(self, account: Account) -> BrowserSession:
        if self._shutting_down:
            raise ServiceError(
                "BROWSER_UNAVAILABLE", "Browser manager is shutting down.", 503, True
            )
        key = self._key(account)
        session = self._sessions.get(key)
        if session is not None and not session.closed:
            return session
        if session is not None:
            await self._close_key_locked(key)

        try:
            from camoufox.async_api import AsyncCamoufox

            profile_path = self._profile_path(account)
            profile_path.mkdir(parents=True, exist_ok=True)
            manager = AsyncCamoufox(
                headless=self.settings.headless,
                persistent_context=True,
                user_data_dir=str(profile_path),
                humanize=True,
            )
            context = await manager.__aenter__()
        except Exception as exc:
            logger.exception("Could not launch Camoufox for account %s", account.id)
            raise ServiceError(
                "BROWSER_UNAVAILABLE",
                "Camoufox could not start. Install the browser and check the "
                "local display/runtime.",
                503,
                True,
            ) from exc

        session = BrowserSession(manager=manager, context=context)
        self._sessions[key] = session
        self._watch_close(key, session)
        return session

    async def open(self, account: Account) -> BrowserSession:
        """Open or return an account session; callers should use lease for operations."""
        async with self._lifecycle_lock(account):
            return await self._open_locked(account)

    async def _ensure_page_locked(self, session: BrowserSession) -> Any:
        if session.closed:
            raise ServiceError("BROWSER_UNAVAILABLE", "The account browser was closed.", 503, True)
        page = session.page
        if page is None:
            page = await session.context.new_page()
        return page

    @asynccontextmanager
    async def lease(self, account: Account) -> AsyncIterator[tuple[BrowserSession, Any]]:
        """Hold lifecycle and session locks while operating on this account's browser.

        Use this around the complete adapter call. It prevents close/restart/reset from
        disposing of a context during an operation and serializes page creation and use.
        """
        async with self._lifecycle_lock(account):
            session = await self._open_locked(account)
            async with session.lock:
                page = await self._ensure_page_locked(session)
                yield session, page

    async def page_for(self, account: Account) -> tuple[BrowserSession, Any]:
        """Return a page after serializing open/page creation.

        This compatibility method does not reserve the browser for later work; prefer
        ``async with lease(account)`` when the page will be used by an adapter.
        """
        async with self._lifecycle_lock(account):
            session = await self._open_locked(account)
            async with session.lock:
                page = await self._ensure_page_locked(session)
                return session, page

    async def _close_key_locked(self, key: tuple[str, UUID]) -> bool:
        session = self._sessions.get(key)
        if session is None:
            return False
        async with session.lock:
            try:
                await session.manager.__aexit__(None, None, None)
            except Exception as exc:
                logger.exception("Camoufox close failed for account %s", key[1])
                raise ServiceError(
                    "BROWSER_CLOSE_FAILED", "Could not close the account browser.", 503, True
                ) from exc
            session.closed = True
            if self._sessions.get(key) is session:
                self._sessions.pop(key, None)
        return True

    async def close(self, account: Account) -> bool:
        async with self._lifecycle_lock(account):
            return await self._close_key_locked(self._key(account))

    async def restart(self, account: Account) -> BrowserSession:
        async with self._lifecycle_lock(account):
            await self._close_key_locked(self._key(account))
            session = await self._open_locked(account)
            async with session.lock:
                await self._ensure_page_locked(session)
            return session

    async def reset(self, account: Account) -> bool:
        """Close and remove only this account's UUID-scoped browser profile."""
        async with self._lifecycle_lock(account):
            await self._close_key_locked(self._key(account))
            profile_path = self._profile_path(account)
            root = self.settings.profile_dir.expanduser().resolve()
            if profile_path.parent != root or profile_path.name != (
                f"{account.platform.value}_{account.id.hex}"
            ):
                raise ServiceError("PROFILE_PATH_INVALID", "Account profile path is invalid.", 500)
            existed = profile_path.exists()
            if existed:
                try:
                    shutil.rmtree(profile_path)
                except OSError as exc:
                    raise ServiceError(
                        "PROFILE_RESET_FAILED",
                        "Could not remove this account's browser profile.",
                        500,
                    ) from exc
            return existed

    def state(self, account: Account) -> BrowserState:
        session = self._sessions.get(self._key(account))
        return BrowserState.RUNNING if session and not session.closed else BrowserState.STOPPED

    async def close_all(self) -> None:
        self._shutting_down = True
        # Include guards for contexts currently opening, not only established sessions.
        for key in list(self._locks):
            guard = self._locks[key]
            async with guard:
                try:
                    await self._close_key_locked(key)
                except ServiceError:
                    logger.exception("Camoufox close failed during application shutdown")


__all__ = ["BrowserSession", "BrowserSessionManager"]
