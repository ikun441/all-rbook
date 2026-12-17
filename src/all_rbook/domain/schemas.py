from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Generic, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Platform(StrEnum):
    XIAOHONGSHU = "xiaohongshu"
    REDNOTE = "rednote"


class LoginState(StrEnum):
    UNKNOWN = "unknown"
    LOGGED_OUT = "logged_out"
    LOGGED_IN = "logged_in"
    CHECK_REQUIRED = "check_required"


class BrowserState(StrEnum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    ERROR = "error"


class RiskState(StrEnum):
    NORMAL = "normal"
    PAUSED = "paused"
    CHECK_REQUIRED = "check_required"


class AccountCreate(BaseModel):
    platform: Platform
    name: str = Field(min_length=1, max_length=100)
    profile_url: str | None = Field(default=None, max_length=500)
    enabled: bool = True


class AccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    profile_url: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None


class RiskResumeRequest(BaseModel):
    checked: bool = False


class Account(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    platform: Platform
    name: str
    profile_url: str | None = None
    enabled: bool
    login_state: LoginState = LoginState.UNKNOWN
    browser_state: BrowserState = BrowserState.STOPPED
    risk_state: RiskState = RiskState.NORMAL
    last_checked_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class Author(BaseModel):
    user_id: str | None = None
    nickname: str | None = None
    avatar_url: str | None = None
    profile_url: str | None = None


class NoteCounts(BaseModel):
    likes: int | None = None
    comments: int | None = None
    favorites: int | None = None
    shares: int | None = None


class Note(BaseModel):
    id: str
    platform: Platform
    account_id: UUID | None = None
    author: Author = Field(default_factory=Author)
    title: str | None = None
    content: str = ""
    type: str = "unknown"
    images: list[str] = Field(default_factory=list)
    video_url: str | None = None
    topics: list[str] = Field(default_factory=list)
    counts: NoteCounts = Field(default_factory=NoteCounts)
    liked: bool | None = None
    favorited: bool | None = None
    published_at: datetime | None = None
    url: str | None = None
    raw: dict[str, Any] | None = Field(default=None, exclude=True)


class Comment(BaseModel):
    id: str
    note_id: str
    author: Author = Field(default_factory=Author)
    content: str
    created_at: datetime | None = None
    reply_to_id: str | None = None
    replies: list["Comment"] = Field(default_factory=list)


class CommentHistory(BaseModel):
    id: int
    account_id: UUID
    platform: Platform
    action_type: str
    note_id: str
    comment_id: str = ""
    content: str
    created_at: datetime


class Notification(BaseModel):
    id: str
    kind: str
    actor: Author = Field(default_factory=Author)
    content: str = ""
    note_id: str | None = None
    comment_id: str | None = None
    created_at: datetime | None = None
    read: bool = False


class Conversation(BaseModel):
    conversation_id: str
    peer: Author = Field(default_factory=Author)
    last_message: str | None = None
    updated_at: datetime | None = None
    unread_count: int = 0


class Message(BaseModel):
    message_id: str
    conversation_id: str
    content: str
    direction: str
    created_at: datetime | None = None


class UserProfile(BaseModel):
    user_id: str
    nickname: str | None = None
    avatar_url: str | None = None
    bio: str | None = None
    profile_url: str | None = None
    stats: dict[str, int | None] = Field(default_factory=dict)


class ActionResult(BaseModel):
    action: str
    status: str = "completed"
    submitted: bool | None = None
    deleted: bool | None = None
    active: bool | None = None
    id: str | None = None
    note_id: str | None = None
    comment_id: str | None = None
    conversation_id: str | None = None
    title: str | None = None
    content: str | None = None
    message: str | None = None


class Operation(BaseModel):
    id: UUID
    account_id: UUID
    platform: Platform
    action: str
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    idempotency_key: str | None = None
    error_code: str | None = None
    summary: str | None = None


class ErrorDetail(BaseModel):
    code: str
    message: str
    retryable: bool = False


T = TypeVar("T")


class ResponseMeta(BaseModel):
    request_id: UUID
    platform: Platform | None = None
    account_id: UUID | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    next_cursor: str | None = None


class ApiResponse(BaseModel, Generic[T]):
    ok: bool = True
    data: T | None = None
    error: ErrorDetail | None = None
    meta: ResponseMeta


class FeedPage(BaseModel):
    items: list[Note]
    next_cursor: str | None = None


class LoginResult(BaseModel):
    account_id: UUID
    browser_state: BrowserState
    login_state: LoginState
    page_url: str | None = None
    message: str


class SearchRequest(BaseModel):
    account_id: UUID
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=20, ge=1, le=100)


class CommentHistoryRequest(BaseModel):
    account_id: UUID
    note_id: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=1000)
    action_type: str = Field(default="commented", pattern="^(commented|replied)$")
    comment_id: str = Field(default="", max_length=300)


class CommentRequest(BaseModel):
    account_id: UUID
    note_id: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=1000)
    force: bool = False
    idempotency_key: str | None = Field(default=None, max_length=100)


class ReplyRequest(CommentRequest):
    comment_id: str = Field(min_length=1, max_length=300)


class ReactionRequest(BaseModel):
    account_id: UUID
    active: bool = True
    idempotency_key: str | None = Field(default=None, max_length=100)


class PublishRequest(BaseModel):
    account_id: UUID
    title: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=5000)
    images: list[str] = Field(default_factory=list, max_length=18)
    video_path: str | None = None
    topics: list[str] = Field(default_factory=list, max_length=20)
    idempotency_key: str | None = Field(default=None, max_length=100)


class SendMessageRequest(BaseModel):
    account_id: UUID
    conversation_id: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=2000)
    idempotency_key: str | None = Field(default=None, max_length=100)


__all__ = [
    "Account",
    "AccountCreate",
    "AccountUpdate",
    "ActionResult",
    "ApiResponse",
    "Author",
    "BrowserState",
    "Comment",
    "CommentHistory",
    "CommentHistoryRequest",
    "CommentRequest",
    "Conversation",
    "ErrorDetail",
    "FeedPage",
    "LoginResult",
    "LoginState",
    "Message",
    "Note",
    "Notification",
    "Operation",
    "Platform",
    "PublishRequest",
    "ReactionRequest",
    "ReplyRequest",
    "ResponseMeta",
    "RiskState",
    "SearchRequest",
    "SendMessageRequest",
    "UserProfile",
]
