from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile

from all_rbook.core.errors import ServiceError
from all_rbook.domain.schemas import (
    AccountCreate,
    AccountUpdate,
    ApiResponse,
    CommentHistoryRequest,
    CommentRequest,
    PublishRequest,
    ReactionRequest,
    ReplyRequest,
    ResponseMeta,
    RiskResumeRequest,
    SearchRequest,
    SendMessageRequest,
)
from all_rbook.services.runtime import Runtime

router = APIRouter(prefix="/api/v1")


def envelope(
    request: Request,
    data: Any,
    *,
    platform: str | None = None,
    account_id: UUID | None = None,
    next_cursor: str | None = None,
) -> dict[str, Any]:
    if platform is None and account_id is not None:
        try:
            platform = service(request).get_account(account_id).platform.value
        except ServiceError:
            pass
    response = ApiResponse(
        data=data,
        meta=ResponseMeta(
            request_id=getattr(request.state, "request_id", uuid4()),
            platform=platform,
            account_id=account_id,
            next_cursor=next_cursor,
        ),
    )
    return response.model_dump(mode="json")


def service(request: Request) -> Runtime:
    return request.app.state.runtime


@router.post("/media/upload")
async def upload_media(request: Request, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    settings = request.app.state.settings
    filename = Path(file.filename or "upload").name
    suffix = Path(filename).suffix.lower()
    image_types = {".jpg", ".jpeg", ".png", ".webp"}
    video_types = {".mp4", ".mov", ".m4v", ".webm"}
    if suffix not in image_types | video_types:
        raise HTTPException(
            status_code=415, detail="仅支持 JPG、PNG、WebP 图片或 MP4、MOV、M4V、WebM 视频。"
        )
    max_bytes = 200 * 1024 * 1024
    target_dir = settings.media_dir.expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{uuid4().hex}{suffix}"
    size = 0
    try:
        with target.open("xb") as output:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(status_code=413, detail="单个媒体文件不能超过 200 MB。")
                output.write(chunk)
        target.chmod(0o600)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        await file.close()
    return envelope(
        request,
        {
            "path": str(target),
            "filename": filename,
            "kind": "video" if suffix in video_types else "image",
            "size_bytes": size,
        },
    )


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    return envelope(request, {"status": "ok", "service": "all-rbook"})


@router.get("/accounts")
async def list_accounts(request: Request) -> dict[str, Any]:
    return envelope(request, service(request).list_accounts())


@router.post("/accounts", status_code=201)
async def create_account(payload: AccountCreate, request: Request) -> dict[str, Any]:
    return envelope(request, service(request).create_account(payload))


@router.get("/accounts/{account_id}")
async def get_account(account_id: UUID, request: Request) -> dict[str, Any]:
    account = service(request).get_account(account_id)
    return envelope(request, account, platform=account.platform.value, account_id=account.id)


@router.patch("/accounts/{account_id}")
async def update_account(
    account_id: UUID, payload: AccountUpdate, request: Request
) -> dict[str, Any]:
    account = service(request).update_account(account_id, payload)
    return envelope(request, account, platform=account.platform.value, account_id=account.id)


@router.delete("/accounts/{account_id}")
async def delete_account(account_id: UUID, request: Request) -> dict[str, Any]:
    account = service(request).get_account(account_id)
    await service(request).delete_account(account_id)
    return envelope(
        request,
        {"deleted": True, "account_id": str(account_id)},
        platform=account.platform.value,
        account_id=account_id,
    )


@router.get("/accounts/{account_id}/status")
async def account_status(account_id: UUID, request: Request) -> dict[str, Any]:
    data = await service(request).account_status(account_id)
    return envelope(request, data, platform=data.get("platform"), account_id=account_id)


@router.post("/accounts/{account_id}/login")
async def account_login(account_id: UUID, request: Request) -> dict[str, Any]:
    data = await service(request).login(account_id)
    return envelope(request, data, account_id=account_id)


@router.get("/accounts/{account_id}/login/qr")
async def account_login_qr(account_id: UUID, request: Request) -> dict[str, Any]:
    data = await service(request).login_qr(account_id)
    return envelope(request, data, account_id=account_id)


@router.post("/accounts/{account_id}/session/reset")
async def reset_account_session(account_id: UUID, request: Request) -> dict[str, Any]:
    data = await service(request).reset_session(account_id)
    return envelope(request, data, account_id=account_id)


@router.post("/accounts/{account_id}/browser/restart")
async def restart_browser(account_id: UUID, request: Request) -> dict[str, Any]:
    data = await service(request).restart_browser(account_id)
    return envelope(request, data, account_id=account_id)


@router.post("/accounts/{account_id}/browser/close")
async def close_browser(account_id: UUID, request: Request) -> dict[str, Any]:
    data = await service(request).close_browser(account_id)
    return envelope(request, data, account_id=account_id)


@router.get("/feed")
async def feed(
    request: Request,
    account_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: str | None = None,
) -> dict[str, Any]:
    data = await service(request).invoke(
        account_id, "feed_list", "feed", limit=limit, cursor=cursor
    )
    return envelope(
        request,
        data,
        platform=service(request).get_account(account_id).platform.value,
        account_id=account_id,
        next_cursor=getattr(data, "next_cursor", None),
    )


@router.post("/search")
async def search(payload: SearchRequest, request: Request) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id, "feed_search", "search", query=payload.query, limit=payload.limit
    )
    return envelope(
        request,
        data,
        platform=service(request).get_account(payload.account_id).platform.value,
        account_id=payload.account_id,
        next_cursor=getattr(data, "next_cursor", None),
    )


@router.get("/notes/{note_id}")
async def note_detail(note_id: str, request: Request, account_id: UUID) -> dict[str, Any]:
    data = await service(request).invoke(account_id, "note_get", "note_detail", note_id=note_id)
    return envelope(
        request,
        data,
        platform=service(request).get_account(account_id).platform.value,
        account_id=account_id,
    )


@router.get("/notes/{note_id}/comments")
async def note_comments(
    note_id: str,
    request: Request,
    account_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    data = await service(request).invoke(
        account_id, "note_comments", "comments", note_id=note_id, limit=limit
    )
    return envelope(
        request,
        data,
        platform=service(request).get_account(account_id).platform.value,
        account_id=account_id,
    )


@router.post("/comments")
async def comment(payload: CommentRequest, request: Request) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id,
        "comment_create",
        "comment",
        payload.note_id,
        payload.content,
        force=payload.force,
        idempotency_key=payload.idempotency_key,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.post("/comments/reply")
async def reply(payload: ReplyRequest, request: Request) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id,
        "comment_reply",
        "reply",
        payload.note_id,
        payload.comment_id,
        payload.content,
        idempotency_key=payload.idempotency_key,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.post("/notes/{note_id}/like")
async def like_note(note_id: str, payload: ReactionRequest, request: Request) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id,
        "note_like",
        "like",
        note_id,
        active=payload.active,
        idempotency_key=payload.idempotency_key,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.post("/notes/{note_id}/favorite")
async def favorite_note(
    note_id: str, payload: ReactionRequest, request: Request
) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id,
        "note_favorite",
        "favorite",
        note_id,
        active=payload.active,
        idempotency_key=payload.idempotency_key,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.post("/notes/publish")
async def publish(payload: PublishRequest, request: Request) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id,
        "note_publish",
        "publish",
        title=payload.title,
        content=payload.content,
        images=payload.images,
        video_path=payload.video_path,
        topics=payload.topics,
        idempotency_key=payload.idempotency_key,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.delete("/notes/{note_id}")
async def delete_note(note_id: str, request: Request, account_id: UUID) -> dict[str, Any]:
    data = await service(request).invoke(
        account_id, "note_delete", "delete_note", note_id, idempotency_key=f"delete:{note_id}"
    )
    return envelope(request, data, account_id=account_id)


@router.get("/users/{user_id}")
async def user_profile(user_id: str, request: Request, account_id: UUID) -> dict[str, Any]:
    data = await service(request).invoke(account_id, "user_get", "user_profile", user_id)
    return envelope(request, data, account_id=account_id)


@router.post("/users/search")
async def user_search(payload: SearchRequest, request: Request) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id, "user_search", "search_users", payload.query, payload.limit
    )
    return envelope(request, data, account_id=payload.account_id)


@router.post("/users/{user_id}/follow")
async def follow_user(user_id: str, payload: ReactionRequest, request: Request) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id,
        "follow_user",
        "follow_user",
        user_id,
        active=payload.active,
        idempotency_key=payload.idempotency_key,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.get("/accounts/{account_id}/notes")
async def account_notes(
    account_id: UUID, request: Request, limit: int = Query(default=20, ge=1, le=100)
) -> dict[str, Any]:
    data = await service(request).invoke(account_id, "user_notes", "own_notes", limit)
    return envelope(request, data, account_id=account_id)


@router.get("/notes/{note_id}/images")
async def note_images(note_id: str, request: Request, account_id: UUID) -> dict[str, Any]:
    data = await service(request).invoke(account_id, "note_images", "note_images", note_id)
    return envelope(request, data, account_id=account_id)


@router.post("/notes/{note_id}/comments/{comment_id}/like")
async def like_comment(
    note_id: str, comment_id: str, payload: ReactionRequest, request: Request
) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id,
        "like_comment",
        "like_comment",
        note_id,
        comment_id,
        active=payload.active,
        idempotency_key=payload.idempotency_key,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.get("/comment-history")
async def comment_history(
    request: Request,
    account_id: UUID,
    note_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
) -> dict[str, Any]:
    data = service(request).comment_history(account_id, note_id, limit)
    return envelope(request, data, account_id=account_id)


@router.post("/comment-history", status_code=201)
async def add_comment_history(
    payload: CommentHistoryRequest, request: Request
) -> dict[str, Any]:
    data = service(request).add_comment_history(
        payload.account_id,
        payload.note_id,
        payload.content,
        payload.action_type,
        payload.comment_id,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.get("/users/{user_id}/notes")
async def user_notes(
    user_id: str,
    request: Request,
    account_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    data = await service(request).invoke(account_id, "user_notes", "user_notes", user_id, limit)
    return envelope(request, data, account_id=account_id)


@router.get("/notifications")
async def notifications(
    request: Request,
    account_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    data = await service(request).invoke(account_id, "notification_list", "notifications", limit)
    return envelope(request, data, account_id=account_id)


@router.get("/conversations")
async def conversations(
    request: Request,
    account_id: UUID,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    data = await service(request).invoke(account_id, "conversation_list", "conversations", limit)
    return envelope(request, data, account_id=account_id)


@router.get("/conversations/{conversation_id}/messages")
async def conversation_messages(
    conversation_id: str,
    request: Request,
    account_id: UUID,
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    data = await service(request).invoke(
        account_id, "conversation_messages", "messages", conversation_id, limit
    )
    return envelope(request, data, account_id=account_id)


@router.post("/messages/send")
async def send_message(payload: SendMessageRequest, request: Request) -> dict[str, Any]:
    data = await service(request).invoke(
        payload.account_id,
        "message_send",
        "send_message",
        payload.conversation_id,
        payload.content,
        idempotency_key=payload.idempotency_key,
    )
    return envelope(request, data, account_id=payload.account_id)


@router.get("/operations")
async def operations(
    request: Request,
    account_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    return envelope(request, service(request).operations(account_id, limit), account_id=account_id)


@router.get("/risk/{account_id}")
async def risk_status(account_id: UUID, request: Request) -> dict[str, Any]:
    account = service(request).get_account(account_id)
    return envelope(
        request,
        {
            "account_id": str(account.id),
            "risk_state": account.risk_state.value,
            "login_state": account.login_state.value,
            "browser_state": account.browser_state.value,
        },
        platform=account.platform.value,
        account_id=account.id,
    )


@router.post("/risk/{account_id}/resume")
async def resume_risk(
    account_id: UUID, payload: RiskResumeRequest, request: Request
) -> dict[str, Any]:
    runtime = service(request)
    data = await runtime.resume_risk(account_id, checked=payload.checked)
    account = runtime.get_account(account_id)
    return envelope(
        request, data, platform=account.platform.value, account_id=account.id
    )


__all__ = ["router", "envelope"]
