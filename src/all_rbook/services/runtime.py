import json
import logging
from typing import Any
from uuid import UUID

from all_rbook.core.config import Settings
from all_rbook.core.errors import ServiceError
from all_rbook.db.store import SQLiteStore
from all_rbook.domain.normalize import normalize_result
from all_rbook.domain.schemas import Account, AccountCreate, AccountUpdate, BrowserState, LoginState
from all_rbook.platforms.adapters import get_adapter
from all_rbook.platforms.browser import BrowserSessionManager

logger = logging.getLogger(__name__)

WRITE_ACTIONS = {
    "comment_create",
    "comment_reply",
    "like_comment",
    "follow_user",
    "note_like",
    "note_favorite",
    "note_publish",
    "note_delete",
    "message_send",
}


def jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, list):
        return [jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    return value


class Runtime:
    def __init__(self, settings: Settings):
        settings.prepare_directories()
        self.settings = settings
        self.store = SQLiteStore(settings.database_path)
        self.browsers = BrowserSessionManager(settings)

    def list_accounts(self) -> list[Account]:
        accounts = self.store.list_accounts()
        return [
            account.model_copy(update={"browser_state": self.browsers.state(account)})
            for account in accounts
        ]

    def create_account(self, payload: AccountCreate) -> Account:
        account = self.store.create_account(payload)
        return account

    def get_account(self, account_id: UUID) -> Account:
        account = self.store.get_account(account_id)
        if account is None:
            raise ServiceError("ACCOUNT_NOT_FOUND", "Account does not exist.", 404)
        return account.model_copy(update={"browser_state": self.browsers.state(account)})

    def update_account(self, account_id: UUID, payload: AccountUpdate) -> Account:
        account = self.store.update_account(account_id, payload)
        if account is None:
            raise ServiceError("ACCOUNT_NOT_FOUND", "Account does not exist.", 404)
        return account.model_copy(update={"browser_state": self.browsers.state(account)})

    async def delete_account(self, account_id: UUID) -> None:
        account = self.get_account(account_id)
        await self.browsers.close(account)
        if not self.store.delete_account(account_id):
            raise ServiceError("ACCOUNT_NOT_FOUND", "Account does not exist.", 404)
        # The UUID-named profile stays on disk for manual recovery; new accounts get new IDs.
        logger.info(
            "Account %s removed; isolated browser profile retained for manual recovery",
            account.id,
        )

    async def login(self, account_id: UUID) -> dict[str, Any]:
        account = self.get_account(account_id)
        if not account.enabled:
            raise ServiceError(
                "ACCOUNT_DISABLED", "Enable this account before opening its login page.", 409
            )
        adapter = get_adapter(account.platform)
        try:
            async with self.browsers.lease(account) as (session, page):
                await adapter.login(page)
                status = await adapter.status(page)
                page_url = page.url
        except Exception as exc:
            self.store.set_account_state(account.id, browser_state=BrowserState.ERROR.value)
            raise self._platform_error(exc) from exc
        login_state = LoginState(status.get("login_state", LoginState.UNKNOWN.value))
        risk_state = self._effective_risk_state(
            account.risk_state.value, status.get("risk_state")
        )
        self.store.set_account_state(
            account.id,
            login_state=login_state.value,
            browser_state=BrowserState.RUNNING.value,
            risk_state=risk_state,
            checked=True,
        )
        return {
            "account_id": str(account.id),
            "browser_state": BrowserState.RUNNING.value,
            "login_state": login_state.value,
            "page_url": page_url,
            "message": (
                "Login page opened in this account's isolated Camoufox window. "
                "Complete login in that window."
            ),
        }

    @staticmethod
    def _effective_risk_state(current: str, observed: Any) -> str:
        if observed == "check_required":
            return "check_required"
        if current in {"paused", "check_required"}:
            return current
        return observed if observed in {"normal", "paused", "check_required"} else current

    async def resume_risk(self, account_id: UUID, *, checked: bool) -> dict[str, Any]:
        account = self.get_account(account_id)
        if self.browsers.state(account) is BrowserState.RUNNING:
            adapter = get_adapter(account.platform)
            try:
                async with self.browsers.lease(account) as (_session, page):
                    status = await adapter.status(page)
            except Exception as exc:
                raise self._platform_error(exc) from exc
            if status.get("risk_state") == "check_required":
                self.store.set_account_state(account.id, risk_state="check_required")
                raise ServiceError(
                    "RISK_PAUSED",
                    "The platform still shows a risk warning; write actions remain paused.",
                    423,
                )
            if not checked:
                raise ServiceError(
                    "VALIDATION_ERROR",
                    "Confirm that you manually reviewed the platform before resuming writes.",
                    422,
                )
        elif not checked:
            raise ServiceError(
                "VALIDATION_ERROR",
                "Confirm that you manually reviewed the platform before resuming writes.",
                422,
            )

        updated = self.store.set_account_state(account.id, risk_state="normal")
        logger.info("Account %s write-risk pause manually cleared", account.id)
        return {
            "account_id": str(account.id),
            "risk_state": updated.risk_state.value if updated else "normal",
        }

    async def login_qr(self, account_id: UUID) -> dict[str, Any]:
        import base64

        login = await self.login(account_id)
        account = self.get_account(account_id)
        selectors = (
            ".login-container .qrcode-img",
            "img.qrcode-img",
            "[class*=qrcode] img",
            "img[class*=qrcode]",
            "canvas[class*=qrcode]",
        )
        async with self.browsers.lease(account) as (_session, page):
            for selector in selectors:
                locator = page.locator(selector).first
                try:
                    if await locator.count() and await locator.is_visible():
                        image = await locator.screenshot(type="png")
                        return {
                            **login,
                            "image_data_url": "data:image/png;base64,"
                            + base64.b64encode(image).decode("ascii"),
                        }
                except Exception:
                    continue
        raise ServiceError(
            "QR_NOT_AVAILABLE",
            "登录页已打开，但二维码尚未显示；请在该账号浏览器窗口完成登录，或稍后刷新二维码。",
            409,
            True,
        )

    async def reset_session(self, account_id: UUID) -> dict[str, Any]:
        account = self.get_account(account_id)
        removed = await self.browsers.reset(account)
        updated = self.store.set_account_state(
            account.id,
            login_state=LoginState.UNKNOWN.value,
            browser_state=BrowserState.STOPPED.value,
        )
        return {
            "account_id": str(account.id),
            "platform": account.platform.value,
            "browser_state": BrowserState.STOPPED.value,
            "login_state": updated.login_state.value if updated else LoginState.UNKNOWN.value,
            "profile_removed": removed,
        }

    def comment_history(
        self, account_id: UUID, note_ref: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        note_id = self._normalize_note_id(note_ref, account_id) if note_ref else None
        return self.store.list_comment_history(account_id, note_id, limit)

    def add_comment_history(
        self, account_id: UUID, note_ref: str, content: str,
        action_type: str = "commented", comment_id: str = ""
    ) -> dict[str, Any]:
        account = self.get_account(account_id)
        if action_type == "replied" and not comment_id:
            raise ServiceError(
                "VALIDATION_ERROR", "回复历史需要填写目标 comment_id。", 422
            )
        note_id = self._normalize_note_id(note_ref, account_id)
        return self.store.add_comment_history(
            account, action_type, note_id, comment_id, content
        )

    def _normalize_note_id(self, note_ref: str, account_id: UUID) -> str:
        account = self.get_account(account_id)
        adapter = get_adapter(account.platform)
        try:
            url = adapter._note_url(note_ref)
            note_id = adapter._note_id_from_url(url)
        except Exception as exc:
            raise self._platform_error(exc) from exc
        if not note_id:
            raise ServiceError("VALIDATION_ERROR", "笔记 ID 或链接无效。", 422)
        return note_id

    async def account_status(self, account_id: UUID) -> dict[str, Any]:
        account = self.get_account(account_id)
        state = self.browsers.state(account)
        data: dict[str, Any] = {
            "account_id": str(account.id),
            "platform": account.platform.value,
            "enabled": account.enabled,
            "browser_state": state.value,
            "login_state": account.login_state.value,
            "risk_state": account.risk_state.value,
            "last_checked_at": account.last_checked_at.isoformat()
            if account.last_checked_at
            else None,
        }
        if state is not BrowserState.RUNNING:
            return data
        adapter = get_adapter(account.platform)
        try:
            async with self.browsers.lease(account) as (_session, page):
                status = await adapter.status(page)
        except Exception as exc:
            raise self._platform_error(exc) from exc
        login_state = LoginState(status.get("login_state", account.login_state.value))
        risk_state = self._effective_risk_state(
            account.risk_state.value, status.get("risk_state")
        )
        updated = self.store.set_account_state(
            account.id, login_state=login_state.value, risk_state=risk_state, checked=True
        )
        data.update(status)
        data["login_state"] = login_state.value
        data["risk_state"] = risk_state
        data["last_checked_at"] = (
            updated.last_checked_at.isoformat() if updated and updated.last_checked_at else None
        )
        return data

    async def restart_browser(self, account_id: UUID) -> dict[str, Any]:
        account = self.get_account(account_id)
        if not account.enabled:
            raise ServiceError(
                "ACCOUNT_DISABLED",
                "Enable this account before restarting its browser.",
                409,
            )
        session = await self.browsers.restart(account)
        page = session.page or await session.context.new_page()
        return {
            "account_id": str(account.id),
            "browser_state": BrowserState.RUNNING.value,
            "page_url": page.url,
        }

    async def close_browser(self, account_id: UUID) -> dict[str, Any]:
        account = self.get_account(account_id)
        closed = await self.browsers.close(account)
        self.store.set_account_state(account.id, browser_state=BrowserState.STOPPED.value)
        return {
            "account_id": str(account.id),
            "browser_state": BrowserState.STOPPED.value,
            "closed": closed,
        }

    async def invoke(
        self,
        account_id: UUID,
        action: str,
        method_name: str,
        *args: Any,
        write: bool | None = None,
        idempotency_key: str | None = None,
        **kwargs: Any,
    ) -> Any:
        account = self.get_account(account_id)
        if not account.enabled:
            raise ServiceError("ACCOUNT_DISABLED", "This account is disabled.", 409)
        if action == "note_publish":
            kwargs = self._validate_publish_media(kwargs)
        force = bool(kwargs.pop("force", False)) if action == "comment_create" else False
        comment_note_id = None
        if action == "comment_create" and args:
            comment_note_id = self._normalize_note_id(str(args[0]), account.id)
        is_write = action in WRITE_ACTIONS if write is None else write
        if idempotency_key:
            existing = self.store.find_idempotent_operation(account.id, action, idempotency_key)
            if existing:
                if existing["status"] == "completed" and existing.get("result_json"):
                    return json.loads(existing["result_json"])
                if existing["status"] == "running":
                    raise ServiceError(
                        "OPERATION_IN_PROGRESS",
                        "An operation with this idempotency key is already running.",
                        409,
                        True,
                    )
                if existing["status"] == "failed":
                    raise ServiceError(
                        existing.get("error_code") or "PREVIOUS_OPERATION_FAILED",
                        "The operation with this idempotency key previously failed.",
                        409,
                    )

        if is_write and account.risk_state in ("paused", "check_required"):
            raise ServiceError(
                "RISK_PAUSED",
                "Write actions are paused until the platform status is checked and handled.",
                423,
            )
        if (
            action == "comment_create"
            and comment_note_id
            and not force
            and self.store.has_commented_on(account.id, comment_note_id)
        ):
            raise ServiceError(
                "DUPLICATE_COMMENT",
                "本账号已有该笔记的评论记录。若确认需要再次评论，请显式设置 force=true。",
                409,
            )
        if is_write and not self.store.reserve_action(
            account.id, "write", self.settings.actions_per_minute
        ):
            raise ServiceError(
                "RATE_LIMITED", "The local per-account write limit has been reached.", 429, True
            )
        operation_id: UUID | None = None
        try:
            new_operation_id, duplicate = self.store.begin_operation(
                account, action, idempotency_key=idempotency_key
            )
            if duplicate:
                if duplicate.get("status") == "completed" and duplicate.get("result_json"):
                    return json.loads(duplicate["result_json"])
                raise ServiceError(
                    "OPERATION_IN_PROGRESS",
                    "An operation with this idempotency key is already running.",
                    409,
                    True,
                )
            operation_id = new_operation_id

            adapter = get_adapter(account.platform)
            self.store.set_account_state(account.id, browser_state=BrowserState.RUNNING.value)
            async with self.browsers.lease(account) as (_session, page):
                if (
                    action == "comment_create"
                    and comment_note_id
                    and not force
                    and self.store.has_commented_on(account.id, comment_note_id)
                ):
                    raise ServiceError(
                        "DUPLICATE_COMMENT",
                        "本账号已有该笔记的评论记录。若确认需要再次评论，请显式设置 force=true。",
                        409,
                    )
                method = getattr(adapter, method_name)
                result = await method(page, *args, **kwargs)
                if isinstance(result, dict) and result.get("submitted") is True:
                    if action == "comment_create" and comment_note_id:
                        self.store.add_comment_history(
                            account, "commented", comment_note_id, "", str(args[1])
                        )
                    elif action == "comment_reply" and len(args) >= 3:
                        reply_note_id = self._normalize_note_id(str(args[0]), account.id)
                        self.store.add_comment_history(
                            account, "replied", reply_note_id, str(args[1]), str(args[2])
                        )
            normalized = normalize_result(action, result, account.id, account.platform)
            result_json = jsonable(normalized)
            cached_result = self._cacheable_idempotency_result(result_json)
            self.store.finish_operation(
                operation_id,
                status="completed",
                summary=f"{action} completed",
                result=cached_result if idempotency_key else None,
            )
            self.store.set_account_state(account.id, browser_state=BrowserState.RUNNING.value)
            return normalized
        except ServiceError as exc:
            if operation_id:
                self.store.finish_operation(
                    operation_id, status="failed", error_code=exc.code, summary=exc.message
                )
            if exc.code == "RISK_PAUSED":
                self.store.set_account_state(account.id, risk_state="paused")
            raise
        except Exception as exc:
            error = self._platform_error(exc)
            if operation_id:
                self.store.finish_operation(
                    operation_id, status="failed", error_code=error.code, summary=error.message
                )
            if error.code == "PLATFORM_CHANGED":
                self.store.set_account_state(account.id, risk_state="check_required")
            elif error.code == "RISK_PAUSED":
                self.store.set_account_state(account.id, risk_state="paused")
            elif error.code == "BROWSER_UNAVAILABLE":
                self.store.set_account_state(account.id, browser_state=BrowserState.ERROR.value)
            raise error from exc
    @staticmethod
    def _cacheable_idempotency_result(result: Any) -> Any:
        if not isinstance(result, dict):
            return result
        cached = dict(result)
        cached.pop("content", None)
        cached.pop("title", None)
        return cached

    def _validate_publish_media(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        media_root = self.settings.media_dir.expanduser().resolve()
        checked = dict(kwargs)
        image_paths: list[str] = []
        for value in checked.get("images", []):
            candidate = self._media_path(value, media_root)
            if candidate.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                raise ServiceError("VALIDATION_ERROR", "图片文件仅支持 JPG、PNG 或 WebP。", 422)
            image_paths.append(str(candidate))
        checked["images"] = image_paths
        video_path = checked.get("video_path")
        if video_path:
            candidate = self._media_path(video_path, media_root)
            if candidate.suffix.lower() not in {".mp4", ".mov", ".m4v", ".webm"}:
                raise ServiceError("VALIDATION_ERROR", "视频文件类型不受支持。", 422)
            checked["video_path"] = str(candidate)
        if image_paths and video_path:
            raise ServiceError("VALIDATION_ERROR", "单篇笔记请选择图片组或视频之一。", 422)
        return checked

    @staticmethod
    def _media_path(value: str, media_root: Any):
        from pathlib import Path

        candidate = Path(value).expanduser().resolve()
        if not candidate.is_relative_to(media_root) or not candidate.is_file():
            raise ServiceError(
                "VALIDATION_ERROR", "媒体文件必须先上传到 all-rbook 的媒体目录。", 422
            )
        return candidate

    @staticmethod
    def _platform_error(exc: Exception) -> ServiceError:
        code = getattr(exc, "code", "PLATFORM_ERROR")
        message = str(exc)[:500] or "The platform operation failed."
        if code not in {
            "PLATFORM_CHANGED",
            "LOGIN_REQUIRED",
            "NOT_FOUND",
            "VALIDATION_ERROR",
            "RATE_LIMITED",
            "RISK_PAUSED",
            "BROWSER_UNAVAILABLE",
        }:
            code = "PLATFORM_ERROR"
        statuses = {
            "LOGIN_REQUIRED": 409,
            "NOT_FOUND": 404,
            "VALIDATION_ERROR": 422,
            "RATE_LIMITED": 429,
            "RISK_PAUSED": 423,
            "PLATFORM_CHANGED": 409,
            "BROWSER_UNAVAILABLE": 503,
            "PLATFORM_ERROR": 502,
        }
        retryable = bool(
            getattr(
                exc, "retryable", code in {"RATE_LIMITED", "PLATFORM_ERROR", "BROWSER_UNAVAILABLE"}
            )
        )
        return ServiceError(code, message, statuses.get(code, 502), retryable=retryable)

    async def shutdown(self) -> None:
        await self.browsers.close_all()

    def operations(self, account_id: UUID | None = None, limit: int = 100) -> list[dict[str, Any]]:
        return self.store.list_operations(account_id, limit)


__all__ = ["Runtime"]
