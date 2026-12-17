from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError

from all_rbook.core.errors import ServiceError
from all_rbook.domain.schemas import AccountCreate, AccountUpdate, Platform, ResponseMeta
from all_rbook.services.runtime import Runtime, jsonable


def _result(
    data: Any, *, account_id: UUID | None = None, platform: str | None = None
) -> dict[str, Any]:
    return {
        "ok": True,
        "data": jsonable(data),
        "error": None,
        "meta": ResponseMeta(
            request_id=uuid4(),
            account_id=account_id,
            platform=platform,
            timestamp=datetime.now(UTC),
        ).model_dump(mode="json", exclude_none=True),
    }


def _error(exc: Exception, *, account_id: UUID | None = None) -> dict[str, Any]:
    if isinstance(exc, ServiceError):
        code, message, retryable = exc.code, exc.message, exc.retryable
    elif isinstance(exc, (ValueError, TypeError, ValidationError)):
        code, message, retryable = "VALIDATION_ERROR", str(exc)[:500], False
    else:
        code, message, retryable = "PLATFORM_ERROR", "The operation could not be completed.", True
    return {
        "ok": False,
        "data": None,
        "error": {"code": code, "message": message, "retryable": retryable},
        "meta": ResponseMeta(request_id=uuid4(), account_id=account_id).model_dump(
            mode="json", exclude_none=True
        ),
    }


def build_mcp(runtime: Runtime) -> FastMCP:
    allowed_hosts = list(runtime.settings.allowed_hosts)
    allowed_hosts.extend(
        host if host.endswith(":*") else f"{host}:*" for host in runtime.settings.allowed_hosts
    )
    origins = [
        f"{scheme}://{host}"
        for host in runtime.settings.allowed_hosts
        for scheme in ("http", "https")
    ]
    origins.extend(
        f"{scheme}://{host.removesuffix(':*')}:*"
        for host in runtime.settings.allowed_hosts
        for scheme in ("http", "https")
    )
    mcp = FastMCP(
        "all-rbook",
        host=runtime.settings.host,
        instructions=(
            "Unified Xiaohongshu and REDnote operations. "
            "Every response follows the all-rbook envelope. "
            "Always select an account explicitly; write operations are rate-limited and logged."
        ),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=origins,
        ),
    )

    @mcp.tool()
    def account_list() -> dict[str, Any]:
        """List all configured accounts and their browser/login state."""
        return _result(runtime.list_accounts())

    @mcp.tool()
    def account_create(platform: str, name: str, profile_url: str | None = None) -> dict[str, Any]:
        """Create an account record; use account_login to open its isolated browser profile."""
        try:
            account = runtime.create_account(
                AccountCreate(platform=Platform(platform), name=name, profile_url=profile_url)
            )
            return _result(account, account_id=account.id, platform=account.platform.value)
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def account_status(account_id: str) -> dict[str, Any]:
        """Read browser, login, and risk state for an account."""
        try:
            account_uuid = UUID(account_id)
            data = await runtime.account_status(account_uuid)
            return _result(data, account_id=account_uuid, platform=data.get("platform"))
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def account_login(account_id: str) -> dict[str, Any]:
        """Open the account's isolated Camoufox browser at the platform login page."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            data = await runtime.login(account_uuid)
            return _result(data, account_id=account_uuid, platform=account.platform.value)
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def account_login_qr(account_id: str) -> dict[str, Any]:
        """Open the account login page and return its QR as a PNG data URL when visible."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            data = await runtime.login_qr(account_uuid)
            return _result(data, account_id=account_uuid, platform=account.platform.value)
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def account_session_reset(account_id: str) -> dict[str, Any]:
        """Close an account browser and remove its local saved login profile."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            data = await runtime.reset_session(account_uuid)
            return _result(data, account_id=account_uuid, platform=account.platform.value)
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def account_update(
        account_id: str,
        name: str | None = None,
        enabled: bool | None = None,
        profile_url: str | None = None,
    ) -> dict[str, Any]:
        """Change account display metadata or enablement."""
        try:
            account_uuid = UUID(account_id)
            fields = {
                key: value
                for key, value in {
                    "name": name,
                    "enabled": enabled,
                    "profile_url": profile_url,
                }.items()
                if value is not None
            }
            account = runtime.update_account(account_uuid, AccountUpdate(**fields))
            return _result(account, account_id=account.id, platform=account.platform.value)
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def account_browser_restart(account_id: str) -> dict[str, Any]:
        """Restart the persistent browser context for one account."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            return _result(
                await runtime.restart_browser(account_uuid),
                account_id=account_uuid,
                platform=account.platform.value,
            )
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def account_browser_close(account_id: str) -> dict[str, Any]:
        """Close the persistent browser context for one account."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            return _result(
                await runtime.close_browser(account_uuid),
                account_id=account_uuid,
                platform=account.platform.value,
            )
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def account_delete(account_id: str) -> dict[str, Any]:
        """Remove an account record; its local profile remains on disk for manual recovery."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            await runtime.delete_account(account_uuid)
            return _result(
                {"deleted": True, "account_id": account_id},
                account_id=account_uuid,
                platform=account.platform.value,
            )
        except Exception as exc:
            return _error(exc)

    async def invoke(
        account_id: str,
        action: str,
        method: str,
        *args: Any,
        write: bool | None = None,
        idempotency_key: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            data = await runtime.invoke(
                account_uuid,
                action,
                method,
                *args,
                write=write,
                idempotency_key=idempotency_key,
                **kwargs,
            )
            return _result(data, account_id=account_uuid, platform=account.platform.value)
        except Exception as exc:
            try:
                account_uuid = UUID(account_id)
            except ValueError:
                account_uuid = None
            return _error(exc, account_id=account_uuid)

    @mcp.tool()
    async def feed_list(
        account_id: str, limit: int = 20, cursor: str | None = None
    ) -> dict[str, Any]:
        """Read the home feed for a selected account."""
        return await invoke(account_id, "feed_list", "feed", limit=limit, cursor=cursor)

    @mcp.tool()
    async def feed_search(account_id: str, query: str, limit: int = 20) -> dict[str, Any]:
        """Search notes by keyword."""
        return await invoke(account_id, "feed_search", "search", query=query, limit=limit)

    @mcp.tool()
    async def note_get(account_id: str, note_id: str) -> dict[str, Any]:
        """Read a note's normalized content and author metadata."""
        return await invoke(account_id, "note_get", "note_detail", note_id=note_id)

    @mcp.tool()
    async def note_comments(account_id: str, note_id: str, limit: int = 50) -> dict[str, Any]:
        """List comments and replies on a note."""
        return await invoke(account_id, "note_comments", "comments", note_id=note_id, limit=limit)

    @mcp.tool()
    async def user_get(account_id: str, user_id: str) -> dict[str, Any]:
        """Read a user profile."""
        return await invoke(account_id, "user_get", "user_profile", user_id)

    @mcp.tool()
    async def user_search(account_id: str, query: str, limit: int = 20) -> dict[str, Any]:
        """Search platform user profiles by keyword."""
        return await invoke(account_id, "user_search", "search_users", query, limit)

    @mcp.tool()
    async def user_notes(account_id: str, user_id: str, limit: int = 20) -> dict[str, Any]:
        """List public notes from a user profile."""
        return await invoke(account_id, "user_notes", "user_notes", user_id, limit)

    @mcp.tool()
    async def account_notes(account_id: str, limit: int = 20) -> dict[str, Any]:
        """List public notes from the selected account's own profile."""
        return await invoke(account_id, "user_notes", "own_notes", limit)

    @mcp.tool()
    async def note_images(account_id: str, note_id: str) -> dict[str, Any]:
        """Return image URLs visible on one note."""
        return await invoke(account_id, "note_images", "note_images", note_id)

    @mcp.tool()
    async def user_follow(
        account_id: str, user_id: str, active: bool = True,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Set the follow state for one user profile."""
        return await invoke(
            account_id, "follow_user", "follow_user", user_id, active=active,
            idempotency_key=idempotency_key,
        )

    @mcp.tool()
    async def comment_create(
        account_id: str, note_id: str, content: str, force: bool = False,
        idempotency_key: str | None = None
    ) -> dict[str, Any]:
        """Post a comment on a note; pass an idempotency key for safe retries."""
        return await invoke(
            account_id,
            "comment_create",
            "comment",
            note_id,
            content,
            force=force,
            idempotency_key=idempotency_key,
        )

    @mcp.tool()
    async def comment_reply(
        account_id: str,
        note_id: str,
        comment_id: str,
        content: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Reply to a comment on a note."""
        return await invoke(
            account_id,
            "comment_reply",
            "reply",
            note_id,
            comment_id,
            content,
            idempotency_key=idempotency_key,
        )

    @mcp.tool()
    async def comment_like(
        account_id: str, note_id: str, comment_id: str, active: bool = True,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Set the like state for a specific comment."""
        return await invoke(
            account_id, "like_comment", "like_comment", note_id, comment_id,
            active=active, idempotency_key=idempotency_key,
        )

    @mcp.tool()
    async def comment_history(
        account_id: str, note_id: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        """Read locally recorded comments and replies, optionally for one note ID or URL."""
        try:
            account_uuid = UUID(account_id)
            return _result(
                runtime.comment_history(account_uuid, note_id, limit),
                account_id=account_uuid,
                platform=runtime.get_account(account_uuid).platform.value,
            )
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def comment_history_add(
        account_id: str, note_id: str, content: str,
        action_type: str = "commented", comment_id: str = "",
    ) -> dict[str, Any]:
        """Manually record a comment or reply sent outside all-rbook."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            result = runtime.add_comment_history(
                account_uuid, note_id, content, action_type, comment_id
            )
            return _result(result, account_id=account_uuid, platform=account.platform.value)
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def note_like(
        account_id: str,
        note_id: str,
        active: bool = True,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Set the note's liked state through its visible platform control."""
        return await invoke(
            account_id,
            "note_like",
            "like",
            note_id,
            active=active,
            idempotency_key=idempotency_key,
        )

    @mcp.tool()
    async def note_favorite(
        account_id: str,
        note_id: str,
        active: bool = True,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Set the note's favorited state through its visible platform control."""
        return await invoke(
            account_id,
            "note_favorite",
            "favorite",
            note_id,
            active=active,
            idempotency_key=idempotency_key,
        )

    @mcp.tool()
    async def note_publish(
        account_id: str,
        title: str,
        content: str,
        images: list[str] | None = None,
        video_path: str | None = None,
        topics: list[str] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Publish a note using the platform's normal editor; image paths must be local files."""
        return await invoke(
            account_id,
            "note_publish",
            "publish",
            title=title,
            content=content,
            images=images or [],
            video_path=video_path,
            topics=topics or [],
            idempotency_key=idempotency_key,
        )

    @mcp.tool()
    async def note_delete(
        account_id: str, note_id: str, idempotency_key: str | None = None
    ) -> dict[str, Any]:
        """Delete one of the account's notes."""
        return await invoke(
            account_id,
            "note_delete",
            "delete_note",
            note_id,
            idempotency_key=idempotency_key or f"delete:{note_id}",
        )

    @mcp.tool()
    async def notification_list(account_id: str, limit: int = 50) -> dict[str, Any]:
        """Read platform notifications."""
        return await invoke(account_id, "notification_list", "notifications", limit)

    @mcp.tool()
    async def conversation_list(account_id: str, limit: int = 50) -> dict[str, Any]:
        """List available direct-message conversations."""
        return await invoke(account_id, "conversation_list", "conversations", limit)

    @mcp.tool()
    async def conversation_messages(
        account_id: str, conversation_id: str, limit: int = 100
    ) -> dict[str, Any]:
        """Read messages in a conversation."""
        return await invoke(account_id, "conversation_messages", "messages", conversation_id, limit)

    @mcp.tool()
    async def message_send(
        account_id: str, conversation_id: str, content: str, idempotency_key: str | None = None
    ) -> dict[str, Any]:
        """Send a message in an existing conversation."""
        return await invoke(
            account_id,
            "message_send",
            "send_message",
            conversation_id,
            content,
            idempotency_key=idempotency_key,
        )

    @mcp.tool()
    async def operation_list(account_id: str | None = None, limit: int = 100) -> dict[str, Any]:
        """List recent per-account operation records without credentials or message bodies."""
        try:
            account_uuid = UUID(account_id) if account_id else None
            return _result(runtime.operations(account_uuid, limit), account_id=account_uuid)
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def risk_status(account_id: str) -> dict[str, Any]:
        """Read local rate-limit and risk pause state for an account."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            return _result(
                {
                    "account_id": str(account.id),
                    "risk_state": account.risk_state.value,
                    "login_state": account.login_state.value,
                    "browser_state": account.browser_state.value,
                },
                account_id=account_uuid,
                platform=account.platform.value,
            )
        except Exception as exc:
            return _error(exc)

    @mcp.tool()
    async def risk_resume(account_id: str, checked: bool = False) -> dict[str, Any]:
        """Resume writes after manual platform review; checked must be true."""
        try:
            account_uuid = UUID(account_id)
            account = runtime.get_account(account_uuid)
            data = await runtime.resume_risk(account_uuid, checked=checked)
            return _result(data, account_id=account_uuid, platform=account.platform.value)
        except Exception as exc:
            return _error(exc)

    return mcp


__all__ = ["build_mcp"]
