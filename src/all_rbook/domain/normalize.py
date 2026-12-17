from typing import Any
from uuid import UUID

from pydantic import ValidationError

from all_rbook.core.errors import ServiceError
from all_rbook.domain.schemas import (
    ActionResult,
    Comment,
    Conversation,
    FeedPage,
    Message,
    Note,
    Notification,
    Platform,
    UserProfile,
)


def _record(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="python", exclude_none=True)
    return {}


def _author(value: Any) -> dict[str, Any]:
    record = _record(value)
    return {
        key: record[key]
        for key in ("user_id", "nickname", "avatar_url", "profile_url")
        if key in record
    }


def _validate(model: type, value: dict[str, Any], *, action: str) -> Any:
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        raise ServiceError(
            "PLATFORM_CHANGED",
            f"The {action} result did not match the all-rbook data contract.",
            502,
            True,
        ) from exc


def normalize_result(action: str, result: Any, account_id: UUID, platform: Platform) -> Any:
    if action in {"feed_list", "feed_search", "user_notes"}:
        data = _record(result)
        items = []
        for raw in data.get("items", []):
            item = _record(raw)
            if not item.get("id"):
                continue
            item["platform"] = platform.value
            item["account_id"] = account_id
            item["author"] = _author(item.get("author"))
            item["counts"] = _record(item.get("counts"))
            items.append(_validate(Note, item, action=action))
        return FeedPage(items=items, next_cursor=data.get("next_cursor"))

    if action == "note_get":
        data = _record(result)
        data["platform"] = platform.value
        data["account_id"] = account_id
        data["author"] = _author(data.get("author"))
        data["counts"] = _record(data.get("counts"))
        return _validate(Note, data, action=action)

    if action == "note_comments":
        data = _record(result)
        comments = []
        for raw in data.get("items", []):
            item = _record(raw)
            if not item.get("id") or not item.get("content"):
                continue
            item["note_id"] = str(item.get("note_id") or data.get("note_id") or "")
            item["author"] = _author(item.get("author"))
            item["replies"] = [
                _validate(
                    Comment,
                    {
                        **_record(reply),
                        "note_id": str(_record(reply).get("note_id") or item["note_id"]),
                        "reply_to_id": _record(reply).get("reply_to_id") or item.get("id"),
                        "author": _author(_record(reply).get("author")),
                        "replies": [],
                    },
                    action=action,
                )
                for reply in item.get("replies", [])
                if _record(reply).get("id") and _record(reply).get("content")
            ]
            comments.append(_validate(Comment, item, action=action))
        return {
            "items": comments,
            "note_id": data.get("note_id"),
            "next_cursor": data.get("next_cursor"),
        }

    if action == "notification_list":
        data = _record(result)
        items = []
        for raw in data.get("items", []):
            item = _record(raw)
            if not item.get("id"):
                continue
            item.setdefault("kind", "activity")
            item.setdefault("actor", {})
            item["actor"] = _author(item.get("actor"))
            item.setdefault("content", "")
            item.setdefault("read", False)
            items.append(_validate(Notification, item, action=action))
        return {"items": items, "next_cursor": data.get("next_cursor")}

    if action == "conversation_list":
        data = _record(result)
        items = []
        for raw in data.get("items", []):
            item = _record(raw)
            identity = item.get("conversation_id") or item.get("id")
            if not identity:
                continue
            normalized = {
                "conversation_id": str(identity),
                "peer": _author(item.get("peer")),
                "last_message": item.get("last_message") or item.get("content"),
                "updated_at": item.get("updated_at"),
                "unread_count": item.get("unread_count", 0),
            }
            items.append(_validate(Conversation, normalized, action=action))
        return {"items": items, "next_cursor": data.get("next_cursor")}

    if action == "conversation_messages":
        data = _record(result)
        conversation_id = str(data.get("conversation_id") or "")
        items = []
        for raw in data.get("items", []):
            item = _record(raw)
            identity = item.get("message_id") or item.get("id")
            if not identity or not item.get("content"):
                continue
            normalized = {
                "message_id": str(identity),
                "conversation_id": str(item.get("conversation_id") or conversation_id),
                "content": str(item.get("content", "")),
                "direction": item.get("direction", "incoming"),
                "created_at": item.get("created_at"),
            }
            items.append(_validate(Message, normalized, action=action))
        return {"items": items, "conversation_id": conversation_id}

    if action == "user_get":
        data = _record(result)
        return _validate(UserProfile, data, action=action)

    if action == "user_search":
        data = _record(result)
        users = []
        for raw in data.get("items", []):
            item = _record(raw)
            if not item.get("user_id"):
                continue
            item.setdefault("stats", {})
            users.append(_validate(UserProfile, item, action=action))
        return {"items": users, "query": data.get("query"), "next_cursor": None}

    if action in {
        "comment_create",
        "comment_reply",
        "note_like",
        "note_favorite",
        "like_comment",
        "follow_user",
        "note_publish",
        "note_delete",
        "message_send",
    }:
        data = _record(result)
        data.setdefault("action", action)
        data.setdefault("status", "submitted" if data.get("submitted") else "completed")
        return _validate(ActionResult, data, action=action)

    return result


__all__ = ["normalize_result"]
