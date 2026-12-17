from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlparse

from all_rbook.domain.schemas import Platform
from all_rbook.platforms.base import PlatformAdapter, PlatformOperationError


class BrowserPlatformAdapter:
    """DOM-based adapter shared by both sites; URLs and labels vary by platform."""

    platform: Platform
    base_url: str
    feed_path: str
    search_path: str
    login_path: str
    creator_path: str
    notification_path: str
    conversation_path: str
    profile_path: str

    # Keep site-specific selectors here so a UI update can be fixed without changing services.
    note_card_selectors = (
        ".note-item",
        ".feeds-page .note-item",
        ".explore-feed .note-item",
        "[data-note-id]",
    )
    comment_selectors = (
        ".comment-item",
        "[class*='commentItem']",
        "[data-comment-id]",
    )
    editor_selectors = (
        "textarea[placeholder*='评论']",
        "textarea[placeholder*='回复']",
        "[contenteditable='true'][data-placeholder*='评论']",
        "[contenteditable='true']",
        "textarea",
        "[role='textbox']",
    )
    reply_editor_selectors = (
        "textarea[placeholder*='回复']",
        "[contenteditable='true'][data-placeholder*='回复']",
        "[contenteditable='true']",
        "textarea",
        "[role='textbox']",
    )

    async def login(self, page: Any) -> dict[str, Any]:
        await self._goto(page, self._url(self.login_path))
        qr = page.locator(".login-container .qrcode-img")
        if await qr.count() == 0:
            await self._click_text(page, ("登录", "登录/注册", "Log in", "Sign in"))
            await page.wait_for_timeout(500)
        state = await self.status(page)
        return {
            **state,
            "page_url": page.url,
            "message": "浏览器已打开登录页面；如需登录，请在此账号对应的窗口中完成操作。",
        }

    async def status(self, page: Any) -> dict[str, Any]:
        current_url = str(getattr(page, "url", ""))
        body = await self._body_text(page)
        logged_in_marker = page.locator(".main-container .user .link-wrapper .channel")
        qr_marker = page.locator(".login-container .qrcode-img")
        if await logged_in_marker.count() > 0:
            login_state = "logged_in"
        elif (
            await qr_marker.count() > 0
            or self._is_login_url(current_url)
            or self._has_any(body, ("扫码登录", "手机号登录", "登录/注册"))
        ):
            login_state = "logged_out"
        elif self._has_any(body, ("退出登录", "切换账号", "个人主页")):
            login_state = "logged_in"
        else:
            login_state = "unknown"
        return {
            "login_state": login_state,
            "browser_state": "running",
            "risk_state": "check_required" if self._has_risk_warning(body) else "normal",
            "page_url": current_url,
        }

    async def feed(self, page: Any, limit: int, cursor: str | None = None) -> dict[str, Any]:
        if cursor:
            raise PlatformOperationError(
                "VALIDATION_ERROR", "当前平台适配器不支持游标翻页，请先移除 cursor。"
            )
        await self._goto(page, self._url(self.feed_path))
        cards = await self._collect_note_cards(page, limit)
        return {"items": cards, "next_cursor": None}

    async def search(self, page: Any, query: str, limit: int) -> dict[str, Any]:
        target = self._url(self.search_path) + quote(query, safe="")
        await self._goto(page, target)
        cards = await self._collect_note_cards(page, limit)
        return {"items": cards, "query": query, "next_cursor": None}

    async def search_users(self, page: Any, query: str, limit: int) -> dict[str, Any]:
        target = self._url(self.search_path) + quote(query, safe="") + "&type=user"
        await self._goto(page, target)
        users = await self._collect_user_cards(page, limit)
        if not users and await self._click_text(page, ("用户", "User"), exact=True):
            await self._wait_after_write(page)
            users = await self._collect_user_cards(page, limit)
        return {"items": users, "query": query, "next_cursor": None}

    async def note_detail(self, page: Any, note_id: str) -> dict[str, Any]:
        note_url = self._note_url(note_id, page)
        await self._goto(page, note_url)
        await self._check_login_or_risk(page, write=False)
        selectors = self.selectors
        title = await self._first_text(page, selectors["title"])
        content = await self._first_text(page, selectors["content"])
        author_name = await self._first_text(page, selectors["author"])
        media = await self._collect_media(page)
        result = {
            "id": self._note_id_from_url(str(getattr(page, "url", note_url))) or note_id,
            "platform": self.platform.value,
            "title": title,
            "content": content or title or "",
            "author": {"nickname": author_name},
            "images": media.get("images", []),
            "video_url": media.get("video_url"),
            "type": "video"
            if media.get("video_url")
            else ("image" if media.get("images") else "unknown"),
            "url": str(getattr(page, "url", note_url)),
            "counts": await self._collect_counts(page),
            "liked": await self._reaction_state(
                page,
                labels=self.labels["like"],
                active_tokens=("已赞", "已点赞", "取消赞", "取消点赞", "liked"),
            ),
            "favorited": await self._reaction_state(
                page,
                labels=self.labels["favorite"],
                active_tokens=("已收藏", "取消收藏", "favorited"),
            ),
        }
        if not title and not content and not media.get("images") and not media.get("video_url"):
            raise PlatformOperationError(
                "NOT_FOUND", "页面没有显示笔记内容；请确认笔记链接有效且当前账号可以访问。"
            )
        return result

    async def comments(self, page: Any, note_id: str, limit: int) -> dict[str, Any]:
        note_url = self._note_url(note_id, page)
        await self._goto(page, note_url)
        await self._check_login_or_risk(page, write=False)
        normalized_id = self._note_id_from_url(note_url) or note_id
        comments = await self._extract_comments(page, normalized_id, limit)
        return {"items": comments, "note_id": normalized_id, "next_cursor": None}

    async def comment(self, page: Any, note_id: str, content: str) -> dict[str, Any]:
        await self._goto(page, self._note_url(note_id, page))
        await self._check_login_or_risk(page, write=True)
        editor = await self._find_editor(page)
        await self._fill_editor(editor, content)
        clicked = await self._click_near_editor(editor, ("发送", "发布", "评论", "Send", "Post"))
        if not clicked:
            raise self._missing_action("评论发送按钮")
        await self._wait_after_write(page)
        return {
            "submitted": True,
            "note_id": note_id,
            "content": content,
            "message": "已提交评论，请在页面确认最终显示状态。",
        }

    async def reply(self, page: Any, note_id: str, comment_id: str, content: str) -> dict[str, Any]:
        if comment_id.startswith("local:"):
            raise PlatformOperationError(
                "NOT_FOUND",
                "此评论没有平台 comment_id，无法精确定位回复对象；请在评论卡片上刷新并确认平台返回的 ID。",
            )
        note_url = self._note_url(note_id, page)
        await self._goto(page, note_url)
        await self._check_login_or_risk(page, write=True)
        selector = ", ".join(self.comment_selectors)
        roots = page.locator(selector)
        target_index = await roots.evaluate_all(
            """(nodes, targetId) => nodes.findIndex((root) => {
              const parts = [root, ...root.querySelectorAll('[data-comment-id], [data-id], [id]')];
              return parts.some((node) => [
                node.getAttribute('data-comment-id'), node.getAttribute('data-id'), node.id
              ].includes(targetId));
            })""",
            comment_id,
        )
        if target_index < 0:
            raise PlatformOperationError(
                "NOT_FOUND",
                "当前页面未找到该评论；请刷新评论列表并确认 comment_id。",
            )
        target_root = roots.nth(target_index)
        opened = await target_root.evaluate(
            """(root) => {
              const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
              const buttons = [...root.querySelectorAll('button,[role="button"],a')];
              const button = buttons.find((el) => /^(回复|reply)$/i.test(
                norm(el.getAttribute('aria-label') || el.innerText)
              ));
              if (!button) return false;
              button.click(); return true;
            }""",
        )
        if not opened:
            raise PlatformOperationError(
                "PLATFORM_CHANGED",
                "已找到评论，但当前页面没有该评论的回复入口；为避免回复到错误位置，操作已停止。",
            )
        editor = await self._find_first_editor(target_root, self.reply_editor_selectors)
        if editor is None:
            raise PlatformOperationError(
                "PLATFORM_CHANGED",
                "回复入口已打开，但回复输入框没有出现在目标评论内；为避免发成普通评论，操作已停止。",
            )
        await self._fill_editor(editor, content)
        clicked = await self._click_near_editor(editor, ("发送", "发布", "回复", "Send", "Reply"))
        if not clicked:
            raise self._missing_action("回复发送按钮")
        await self._wait_after_write(page)
        return {
            "submitted": True,
            "note_id": note_id,
            "comment_id": comment_id,
            "content": content,
            "message": "已提交回复，请在页面确认最终显示状态。",
        }

    async def like(self, page: Any, note_id: str, active: bool = True) -> dict[str, Any]:
        return await self._set_reaction(
            page,
            note_id,
            action="like",
            labels=self.labels["like"],
            active_tokens=("已赞", "已点赞", "取消赞", "取消点赞", "liked"),
            active=active,
        )

    async def favorite(self, page: Any, note_id: str, active: bool = True) -> dict[str, Any]:
        return await self._set_reaction(
            page,
            note_id,
            action="favorite",
            labels=self.labels["favorite"],
            active_tokens=("已收藏", "取消收藏", "favorited"),
            active=active,
        )

    async def like_comment(
        self, page: Any, note_id: str, comment_id: str, active: bool = True
    ) -> dict[str, Any]:
        if comment_id.startswith("local:"):
            raise PlatformOperationError(
                "NOT_FOUND", "此评论没有平台 comment_id，无法安全定位点赞对象。"
            )
        await self._goto(page, self._note_url(note_id, page))
        await self._check_login_or_risk(page, write=True)
        selectors = list(self.comment_selectors)
        labels = ("赞", "点赞", "Like")
        active_tokens = ("已赞", "已点赞", "取消赞", "取消点赞", "unlike")

        async def read_state() -> bool | None:
            return await page.evaluate(
                """({selectors, commentId, labels, activeTokens}) => {
                  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                  const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                  const roots = []; const seen = new Set();
                  for (const selector of selectors) {
                    for (const root of document.querySelectorAll(selector)) {
                      if (!seen.has(root)) { seen.add(root); roots.push(root); }
                    }
                  }
                  const root = roots.find((item) => {
                    const parts = [item, ...item.querySelectorAll('[data-comment-id], [data-id], [id]')];
                    return parts.some((node) => [node.getAttribute('data-comment-id'),
                      node.getAttribute('data-id'), node.id].includes(commentId));
                  });
                  if (!root) return null;
                  const controls = [...root.querySelectorAll('button,[role="button"]')].filter(visible);
                  const hit = controls.find((el) => {
                    const text = norm(el.getAttribute('aria-label') || el.innerText || '');
                    return labels.some((label) => text.toLowerCase().includes(label.toLowerCase()));
                  });
                  if (!hit) return null;
                  const text = norm(hit.getAttribute('aria-label') || hit.innerText || '');
                  const classes = String(hit.className || '');
                  return hit.getAttribute('aria-pressed') === 'true' ||
                    /(^|[-_ ])(active|liked)([-_ ]|$)/i.test(classes) ||
                    activeTokens.some((token) => text.toLowerCase().includes(token.toLowerCase()));
                }""",
                {
                    "selectors": selectors,
                    "commentId": comment_id,
                    "labels": list(labels),
                    "activeTokens": list(active_tokens),
                },
            )

        current = await read_state()
        if current is None:
            raise self._missing_action("目标评论的点赞按钮")
        if current != active:
            clicked = await page.evaluate(
                """({selectors, commentId, labels}) => {
                  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                  const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                  const roots = []; const seen = new Set();
                  for (const selector of selectors) {
                    for (const root of document.querySelectorAll(selector)) {
                      if (!seen.has(root)) { seen.add(root); roots.push(root); }
                    }
                  }
                  const root = roots.find((item) => {
                    const parts = [item, ...item.querySelectorAll('[data-comment-id], [data-id], [id]')];
                    return parts.some((node) => [node.getAttribute('data-comment-id'),
                      node.getAttribute('data-id'), node.id].includes(commentId));
                  });
                  if (!root) return false;
                  const controls = [...root.querySelectorAll('button,[role="button"]')].filter(visible);
                  const hit = controls.find((el) => {
                    const text = norm(el.getAttribute('aria-label') || el.innerText || '');
                    return labels.some((label) => text.toLowerCase().includes(label.toLowerCase()));
                  });
                  if (!hit) return false; hit.click(); return true;
                }""",
                {"selectors": selectors, "commentId": comment_id, "labels": list(labels)},
            )
            if not clicked:
                raise self._missing_action("目标评论的点赞按钮")
            await self._wait_after_write(page)
            if await read_state() is not active:
                raise PlatformOperationError(
                    "PLATFORM_ERROR", "评论点赞状态未能在页面确认，请检查评论后再重试。"
                )
        return {"active": active, "action": "like_comment", "note_id": note_id, "comment_id": comment_id}

    async def follow_user(self, page: Any, user_id: str, active: bool = True) -> dict[str, Any]:
        await self._goto(page, self._profile_url(user_id))
        await self._check_login_or_risk(page, write=True)
        labels = ("关注", "已关注", "取消关注", "Follow", "Following", "Unfollow")
        active_tokens = ("已关注", "取消关注", "following", "unfollow")

        async def read_state() -> bool | None:
            return await page.evaluate(
                """({labels, activeTokens}) => {
                  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                  const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                  const controls = [...document.querySelectorAll('button,[role="button"],a')].filter(visible);
                  const candidates = controls.map((el) => ({el, text: norm(el.getAttribute('aria-label') || el.innerText || '')}))
                    .filter(({text}) => labels.some((label) => text.toLowerCase().includes(label.toLowerCase())));
                  if (!candidates.length) return null;
                  const hit = candidates[candidates.length - 1];
                  return hit.el.getAttribute('aria-pressed') === 'true' ||
                    activeTokens.some((token) => hit.text.toLowerCase().includes(token.toLowerCase()));
                }""",
                {"labels": list(labels), "activeTokens": list(active_tokens)},
            )

        current = await read_state()
        if current is None:
            raise self._missing_action("用户主页的关注按钮")
        if current != active:
            clicked = await page.evaluate(
                """({labels, activeTokens, active}) => {
                  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                  const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                  const controls = [...document.querySelectorAll('button,[role="button"],a')].filter(visible);
                  const candidates = controls.map((el) => ({el, text: norm(el.getAttribute('aria-label') || el.innerText || '')}))
                    .filter(({text}) => labels.some((label) => text.toLowerCase().includes(label.toLowerCase())));
                  const hit = candidates.find(({text}) => active
                    ? !activeTokens.some((token) => text.toLowerCase().includes(token.toLowerCase()))
                    : activeTokens.some((token) => text.toLowerCase().includes(token.toLowerCase())));
                  if (!hit) return false; hit.el.click(); return true;
                }""",
                {"labels": list(labels), "activeTokens": list(active_tokens), "active": active},
            )
            if not clicked:
                raise self._missing_action("用户主页的关注按钮")
            await self._wait_after_write(page)
            if await read_state() is not active:
                raise PlatformOperationError(
                    "PLATFORM_ERROR", "关注状态未能在页面确认，请检查用户主页后再重试。"
                )
        return {"active": active, "action": "follow_user", "user_id": user_id}

    async def note_images(self, page: Any, note_id: str) -> dict[str, Any]:
        note_url = self._note_url(note_id, page)
        await self._goto(page, note_url)
        await self._check_login_or_risk(page, write=False)
        media = await self._collect_media(page)
        return {"note_id": self._note_id_from_url(note_url) or note_id, "images": media["images"]}

    async def publish(
        self,
        page: Any,
        title: str,
        content: str,
        images: list[str],
        video_path: str | None,
        topics: list[str],
    ) -> dict[str, Any]:
        await self._goto(page, self._url(self.creator_path))
        await self._check_login_or_risk(page, write=True)
        if images and video_path:
            raise PlatformOperationError(
                "VALIDATION_ERROR", "单篇笔记请在图片组和视频之间选择一种媒体类型。"
            )
        paths = [str(Path(item).expanduser().resolve()) for item in images]
        if video_path:
            paths.append(str(Path(video_path).expanduser().resolve()))
        for path in paths:
            if not Path(path).is_file():
                raise PlatformOperationError(
                    "VALIDATION_ERROR", f"媒体文件不存在或不可读：{Path(path).name}。"
                )
        if paths:
            media_kind = "video" if video_path else "image"
            file_inputs = page.locator(f"input[type='file'][accept*='{media_kind}']")
            if await file_inputs.count() == 0:
                file_inputs = page.locator("input[type='file']")
            if await file_inputs.count() == 0:
                raise PlatformOperationError(
                    "PLATFORM_CHANGED", "发布页没有找到媒体上传入口，请检查平台页面结构。"
                )
            await file_inputs.first.set_input_files(paths)
            await page.wait_for_timeout(900)
        title_editor = await self._find_first_editor(page, self.selectors["publish_title"])
        if title_editor:
            await self._fill_editor(title_editor, title)
        body_editor = await self._find_first_editor(page, self.selectors["publish_content"])
        if not body_editor:
            raise PlatformOperationError(
                "PLATFORM_CHANGED", "发布页没有找到标题/正文输入框，未提交内容。"
            )
        await self._fill_editor(body_editor, content)
        if topics:
            topic_text = " ".join(f"#{item.lstrip('#')}" for item in topics)
            await self._fill_editor(body_editor, f"{content}\n{topic_text}")
        submitted = await self._click_text(page, self.labels["publish_submit"])
        if not submitted:
            raise self._missing_action("发布按钮")
        await self._wait_after_write(page)
        success = await self._page_contains_any(
            page, ("发布成功", "已发布", "查看笔记", "Published")
        )
        if not success:
            raise PlatformOperationError(
                "PLATFORM_ERROR",
                "发布请求已提交，但页面没有出现成功提示。请先检查个人主页，确认结果后再重试。",
            )
        return {"submitted": True, "title": title, "message": "平台已显示发布成功。"}

    async def delete_note(self, page: Any, note_id: str) -> dict[str, Any]:
        await self._goto(page, self._note_url(note_id, page))
        await self._check_login_or_risk(page, write=True)
        clicked = await self._click_text(page, self.labels["more"])
        if not clicked:
            raise self._missing_action("笔记操作菜单")
        deleted = await self._click_text(page, self.labels["delete"])
        if not deleted:
            raise self._missing_action("删除笔记选项")
        await page.wait_for_timeout(250)
        confirmed = await self._click_text(page, self.labels["confirm"])
        if not confirmed:
            raise PlatformOperationError(
                "PLATFORM_CHANGED", "删除确认框未出现；为避免误操作，已停止删除。"
            )
        await self._wait_after_write(page)
        success = await self._page_contains_any(
            page, ("删除成功", "已删除", "笔记不存在", "Deleted")
        )
        if not success:
            raise PlatformOperationError(
                "PLATFORM_ERROR", "删除请求已提交但无法确认结果；请检查笔记状态后再操作。"
            )
        return {"deleted": True, "note_id": note_id}

    async def notifications(self, page: Any, limit: int) -> dict[str, Any]:
        await self._goto(page, self._url(self.notification_path))
        text_items = await self._extract_text_cards(
            page,
            (".notification-item", "[class*='notificationItem']", "[class*='notice-item']"),
            limit,
        )
        return {"items": text_items, "next_cursor": None}

    async def user_profile(self, page: Any, user_id: str) -> dict[str, Any]:
        await self._goto(page, self._profile_url(user_id))
        selectors = self.selectors
        return {
            "user_id": user_id,
            "nickname": await self._first_text(page, selectors["profile_name"]),
            "bio": await self._first_text(page, selectors["profile_bio"]),
            "profile_url": str(getattr(page, "url", self._profile_url(user_id))),
            "stats": await self._collect_profile_stats(page),
        }

    async def user_notes(self, page: Any, user_id: str, limit: int) -> dict[str, Any]:
        await self._goto(page, self._profile_url(user_id))
        return {"items": await self._collect_note_cards(page, limit), "user_id": user_id}

    async def own_notes(self, page: Any, limit: int) -> dict[str, Any]:
        await self._goto(page, self._url(self.feed_path))
        await self._check_login_or_risk(page, write=False)
        current_profile = await page.evaluate(
            r"""() => {
              const links = [...document.querySelectorAll(
                '.main-container .user .link-wrapper[href*="/user/profile/"], ' +
                '.main-container .user .link-wrapper a[href*="/user/profile/"], ' +
                'nav a[href*="/user/profile/"], [role="navigation"] a[href*="/user/profile/"], ' +
                'aside a[href*="/user/profile/"], .sidebar a[href*="/user/profile/"]'
              )];
              const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
              const selfLabels = new Set(['我', '我的', '个人主页', '个人中心', 'me', 'my profile']);
              const link = links.find((el) => {
                if (!visible(el)) return false;
                const labels = [el.innerText, el.getAttribute('aria-label'), el.getAttribute('title')]
                  .map((value) => (value || '').replace(/\s+/g, ' ').trim().toLowerCase());
                return labels.some((label) => selfLabels.has(label));
              });
              return link?.href || null;
            }"""
        )
        if not current_profile:
            raise PlatformOperationError(
                "PLATFORM_CHANGED", "当前页面没有可识别的个人主页入口，请先登录并打开平台首页。"
            )
        await self._goto(page, self._profile_url(current_profile))
        items = await self._collect_note_cards(page, limit)
        return {"items": items, "user_id": self._user_id_from_url(page.url), "next_cursor": None}

    async def conversations(self, page: Any, limit: int) -> dict[str, Any]:
        await self._goto(page, self._url(self.conversation_path))
        items = await self._extract_text_cards(
            page,
            (".conversation-item", "[class*='conversationItem']", "[class*='chat-item']"),
            limit,
        )
        return {"items": items, "next_cursor": None}

    async def messages(self, page: Any, conversation_id: str, limit: int) -> dict[str, Any]:
        await self._goto(page, self._conversation_url(conversation_id))
        items = await self._extract_text_cards(
            page, (".message-item", "[class*='messageItem']", "[class*='message-item']"), limit
        )
        return {"items": items, "conversation_id": conversation_id}

    async def send_message(self, page: Any, conversation_id: str, content: str) -> dict[str, Any]:
        await self._goto(page, self._conversation_url(conversation_id))
        await self._check_login_or_risk(page, write=True)
        editor = await self._find_editor(page)
        await self._fill_editor(editor, content)
        sent = await self._click_near_editor(editor, ("发送", "Send"))
        if not sent:
            raise self._missing_action("私信发送按钮")
        await self._wait_after_write(page)
        return {
            "submitted": True,
            "conversation_id": conversation_id,
            "content": content,
            "message": "已提交私信，请在页面确认最终发送状态。",
        }

    async def _reaction_state(
        self,
        page: Any,
        *,
        labels: tuple[str, ...],
        active_tokens: tuple[str, ...],
    ) -> bool | None:
        try:
            state = await page.evaluate(
                """({labels, activeTokens}) => {
              const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
              const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
              const candidates = [...document.querySelectorAll('button,[role="button"]')]
                .filter(visible)
                .map((el) => ({el, label: norm(el.getAttribute('aria-label') || el.innerText || '')}))
                .filter(({label}) => labels.some((token) => label.toLowerCase().includes(token.toLowerCase())));
              if (!candidates.length) return null;
              const hit = candidates[candidates.length - 1];
              const pressed = hit.el.getAttribute('aria-pressed') === 'true';
              return pressed || activeTokens.some((token) => hit.label.toLowerCase().includes(token.toLowerCase()));
            }""",
                {"labels": list(labels), "activeTokens": list(active_tokens)},
            )
            return state if isinstance(state, bool) else None
        except Exception:
            return None

    async def _set_reaction(
        self,
        page: Any,
        note_id: str,
        *,
        action: str,
        labels: tuple[str, ...],
        active_tokens: tuple[str, ...],
        active: bool,
    ) -> dict[str, Any]:
        await self._goto(page, self._note_url(note_id, page))
        await self._check_login_or_risk(page, write=True)
        current = await self._reaction_state(
            page, labels=labels, active_tokens=active_tokens
        )
        if current is None:
            raise self._missing_action(f"{action}按钮")
        if current != active:
            clicked = await page.evaluate(
                """({labels}) => {
                  const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                  const candidates = [...document.querySelectorAll('button,[role="button"]')]
                    .filter(visible)
                    .map((el) => ({el, label: norm(el.getAttribute('aria-label') || el.innerText || '')}))
                    .filter(({label}) => labels.some((token) => label.toLowerCase().includes(token.toLowerCase())));
                  if (!candidates.length) return false;
                  candidates[candidates.length - 1].el.click(); return true;
                }""",
                {"labels": list(labels)},
            )
            if not clicked:
                raise self._missing_action(f"{action}按钮")
            await self._wait_after_write(page)
            verified = await self._reaction_state(
                page, labels=labels, active_tokens=active_tokens
            )
            if verified is not active:
                raise PlatformOperationError(
                    "PLATFORM_ERROR",
                    f"{action}状态已提交，但页面没有确认目标状态；请检查帖子后再重试。",
                )
        return {"active": active, "action": action, "note_id": note_id}

    async def _collect_note_cards(self, page: Any, limit: int) -> list[dict[str, Any]]:
        js = """({selectors, maxItems}) => {
          const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
          const out = []; const seen = new Set();
          const anchors = [...document.querySelectorAll('a[href*="/explore/"], a[href*="/discovery/item/"]')];
          const candidates = [];
          for (const anchor of anchors) {
            const card = anchor.closest('.note-item, [data-note-id], section, article') || anchor;
            const href = anchor.href || '';
            if (!visible(card) || !href || seen.has(href)) continue;
            seen.add(href); candidates.push(card);
          }
          for (const selector of selectors) {
            for (const card of document.querySelectorAll(selector)) {
              const anchor = card.querySelector('a[href*="/explore/"], a[href*="/discovery/item/"]');
              if (!anchor || !anchor.href || !visible(card) || seen.has(anchor.href)) continue;
              seen.add(anchor.href); candidates.push(card);
            }
          }
          for (const card of candidates.slice(0, maxItems)) {
            const link = card.querySelector('a[href*="/explore/"], a[href*="/discovery/item/"]');
            const img = card.querySelector('img');
            const titleEl = card.querySelector('.title, [class*="title"], h3, h2');
            const authorEl = card.querySelector('[class*="author"], [class*="nickname"]');
            out.push({
              url: link?.href || null,
              id: card.getAttribute('data-note-id') || link?.href?.split('/').filter(Boolean).at(-1) || null,
              title: (titleEl?.innerText || '').trim() || (link?.innerText || '').trim(),
              content: (card.innerText || '').trim().slice(0, 1600),
              author: {nickname: (authorEl?.innerText || '').trim() || null},
              images: img?.src ? [img.src] : [],
              type: card.querySelector('video') ? 'video' : (img ? 'image' : 'unknown')
            });
          }
          return out;
        }"""
        try:
            items = await page.evaluate(
                js, {"selectors": list(self.note_card_selectors), "maxItems": limit}
            )
            for item in items:
                self._remember_note_url(page, item.get("url"))
                item["id"] = (
                    self._note_id_from_url(item.get("url") or "")
                    or str(item.get("id") or "")
                )
            return items
        except Exception as exc:
            raise self._browser_error("读取笔记列表失败", exc) from exc

    async def _extract_comments(self, page: Any, note_id: str, limit: int) -> list[dict[str, Any]]:
        js = """({selectors, noteId, maxItems}) => {
          const all = []; const seen = new Set();
          for (const selector of selectors) {
            for (const el of document.querySelectorAll(selector)) {
              if (!seen.has(el)) { seen.add(el); all.push(el); }
            }
          }
          const read = (el, parentId = null) => {
            const author = el.querySelector('[class*="author"], [class*="nickname"], .name');
            const body = el.querySelector(':scope > [class*="content"], :scope > .note-text, :scope > p') || el;
            const id = el.getAttribute('data-comment-id') || el.getAttribute('data-id') || el.id || null;
            return { id, note_id: noteId, author: {nickname: (author?.innerText || '').trim() || null},
              content: (body.innerText || '').trim(), reply_to_id: parentId, replies: [] };
          };
          const roots = all.filter((el) => !all.some((other) => other !== el && other.contains(el)));
          const result = [];
          for (const root of roots) {
            const parent = read(root);
            if (!parent.content) continue;
            for (const child of all.filter((el) => el !== root && root.contains(el))) {
              const reply = read(child, parent.id);
              if (reply.content) parent.replies.push(reply);
            }
            result.push(parent);
            if (result.length >= maxItems) break;
          }
          return result;
        }"""
        try:
            comments = await page.evaluate(
                js,
                {"selectors": list(self.comment_selectors), "noteId": note_id, "maxItems": limit},
            )
        except Exception as exc:
            raise self._browser_error("读取评论列表失败", exc) from exc
        for item in comments:
            if not item.get("id"):
                fingerprint = f"{item.get('author', {}).get('nickname', '')}\0{item['content']}"
                item["id"] = f"local:{hashlib.sha1(fingerprint.encode()).hexdigest()[:16]}"
        return comments

    async def _collect_media(self, page: Any) -> dict[str, Any]:
        try:
            return await page.evaluate(
                """() => ({
                  images: [...new Set([...document.querySelectorAll('img')]
                    .filter((img) => img.naturalWidth > 180 && img.naturalHeight > 100)
                    .map((img) => img.currentSrc || img.src).filter(Boolean))].slice(0, 18),
                  video_url: document.querySelector('video source')?.src || document.querySelector('video')?.currentSrc || null
                })"""
            )
        except Exception:
            return {"images": [], "video_url": None}

    async def _collect_counts(self, page: Any) -> dict[str, int | None]:
        try:
            return await page.evaluate(
                """() => {
                  const text = document.body.innerText || '';
                  const pick = (tokens) => {
                    const token = tokens.find((value) => text.includes(value));
                    if (!token) return null;
                    const match = text.slice(text.indexOf(token), text.indexOf(token) + 40).match(/(\\d+(?:\\.\\d+)?[万wWkK]?)/);
                    if (!match) return null;
                    const raw = match[1]; const num = parseFloat(raw);
                    return Math.round(num * (/[万wW]/i.test(raw) ? 10000 : /k/i.test(raw) ? 1000 : 1));
                  };
                  return {likes: pick(['赞', 'Like']), comments: pick(['评论', 'Comment']), favorites: pick(['收藏', 'Favorite'])};
                }"""
            )
        except Exception:
            return {"likes": None, "comments": None, "favorites": None}

    async def _collect_profile_stats(self, page: Any) -> dict[str, int | None]:
        try:
            return await page.evaluate(
                """() => {
                  const text = document.body.innerText || '';
                  const find = (label) => {
                    const idx = text.indexOf(label); if (idx < 0) return null;
                    const part = text.slice(Math.max(0, idx - 20), idx + 40);
                    const match = part.match(/(\\d+(?:\\.\\d+)?[万wWkK]?)/);
                    if (!match) return null;
                    const raw = match[1]; const n = parseFloat(raw);
                    return Math.round(n * (/[万wW]/i.test(raw) ? 10000 : /k/i.test(raw) ? 1000 : 1));
                  };
                  return {followers: find('粉丝'), following: find('关注'), likes: find('获赞')};
                }"""
            )
        except Exception:
            return {"followers": None, "following": None, "likes": None}

    async def _extract_text_cards(
        self, page: Any, selectors: tuple[str, ...], limit: int
    ) -> list[dict[str, Any]]:
        js = """({selectors, maxItems}) => {
          const found = new Set(); const result = [];
          for (const selector of selectors) {
            for (const el of document.querySelectorAll(selector)) {
              if (found.has(el)) continue; found.add(el);
              const text = (el.innerText || '').trim(); if (!text) continue;
              const link = el.querySelector('a[href]');
              result.push({id: el.getAttribute('data-id') || el.getAttribute('data-message-id') || link?.href || String(result.length),
                content: text.slice(0, 2000), url: link?.href || null, read: !/未读|unread/i.test(text)});
              if (result.length >= maxItems) return result;
            }
          }
          return result;
        }"""
        try:
            return await page.evaluate(
                js, {"selectors": list(selectors), "maxItems": limit}
            )
        except Exception as exc:
            raise self._browser_error("读取页面列表失败", exc) from exc

    async def _find_editor(self, page: Any) -> Any:
        editor = await self._find_first_editor(page, self.editor_selectors)
        if editor is None:
            raise PlatformOperationError(
                "PLATFORM_CHANGED",
                "页面没有找到可用的文本输入框；请确认当前账号已登录且目标页面已加载。",
            )
        return editor

    async def _click_text(
        self, page: Any, labels: tuple[str, ...], *, exact: bool = False
    ) -> bool:
        """Click a visible platform control whose rendered label matches a known action."""
        try:
            return bool(
                await page.evaluate(
                    """({labels, exact}) => {
                      const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                      const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                      const nodes = [...document.querySelectorAll('button,[role="button"],a,[class*="button"]')]
                        .filter((el) => visible(el) && !el.disabled);
                      for (const label of labels) {
                        const hit = nodes.find((el) => {
                          const text = norm(el.getAttribute('aria-label') || el.getAttribute('title') || el.innerText);
                          return exact ? text.toLowerCase() === label.toLowerCase()
                            : text.toLowerCase().includes(label.toLowerCase());
                        });
                        if (hit) { hit.click(); return true; }
                      }
                      return false;
                    }""",
                    {"labels": list(labels), "exact": exact},
                )
            )
        except Exception:
            return False

    async def _collect_user_cards(self, page: Any, limit: int) -> list[dict[str, Any]]:
        try:
            return await page.evaluate(
                """(maxItems) => {
                  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                  const links = [...document.querySelectorAll('a[href*="/user/profile/"]')].filter(visible);
                  const seen = new Set(); const users = [];
                  for (const link of links) {
                    const url = new URL(link.href);
                    const parts = url.pathname.split('/').filter(Boolean);
                    const index = parts.indexOf('profile');
                    const userId = index >= 0 ? decodeURIComponent(parts[index + 1] || '') : '';
                    if (!userId || seen.has(userId)) continue;
                    seen.add(userId);
                    const card = link.closest('section,article,li,[class*="user"]') || link;
                    const image = card.querySelector('img');
                    const name = (card.querySelector('[class*="name"],[class*="nickname"],h3,h2')?.innerText || link.innerText || '').trim();
                    users.push({user_id:userId,nickname:name || null,avatar_url:image?.src || null,profile_url:link.href});
                    if (users.length >= maxItems) break;
                  }
                  return users;
                }""", limit
            )
        except Exception as exc:
            raise self._browser_error("读取用户搜索结果失败", exc) from exc

    async def _find_first_editor(self, page: Any, selectors: tuple[str, ...]) -> Any | None:
        for selector in selectors:
            try:
                locator = page.locator(selector)
                for index in range(min(await locator.count(), 5)):
                    item = locator.nth(index)
                    if await item.is_visible() and await item.is_enabled():
                        return item
            except Exception:
                continue
        return None

    async def _fill_editor(self, editor: Any, content: str) -> None:
        try:
            await editor.fill(content)
        except Exception:
            try:
                await editor.click()
                await editor.press("Control+A")
                await editor.type(content, delay=35)
            except Exception as exc:
                raise self._browser_error("填写文本失败", exc) from exc

    async def _click_near_editor(self, editor: Any, labels: tuple[str, ...]) -> bool:
        try:
            result = await editor.evaluate(
                """(el, labels) => {
                  const norm = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                  const visible = (node) => !!(node.offsetWidth || node.offsetHeight || node.getClientRects().length);
                  let root = el.closest('form') || el.parentElement?.parentElement || document.body;
                  const buttons = [...root.querySelectorAll('button,[role="button"],a')].filter(visible);
                  let hit = buttons.find((node) => labels.some((label) => norm(node.getAttribute('aria-label') || node.innerText).toLowerCase() === label.toLowerCase()));
                  if (!hit) hit = buttons.find((node) => labels.some((label) => norm(node.getAttribute('aria-label') || node.innerText).toLowerCase().includes(label.toLowerCase())));
                  if (!hit) return false; hit.click(); return true;
                }""",
                list(labels),
            )
            return bool(result)
        except Exception:
            return False

    async def _goto(self, page: Any, url: str) -> None:
        try:
            if not self._is_allowed_url(url):
                raise PlatformOperationError("VALIDATION_ERROR", "仅允许访问配置的平台站点页面。")
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            if not self._is_allowed_url(str(getattr(page, "url", ""))):
                raise PlatformOperationError(
                    "VALIDATION_ERROR", "平台页面重定向到了未允许的站点，操作已停止。"
                )
            try:
                await page.wait_for_load_state("networkidle", timeout=3500)
            except Exception:
                pass
            if not self._is_allowed_url(str(getattr(page, "url", ""))):
                raise PlatformOperationError(
                    "VALIDATION_ERROR", "平台页面跳转到了未允许的站点，操作已停止。"
                )
            await page.wait_for_timeout(350)
        except PlatformOperationError:
            raise
        except Exception as exc:
            raise self._browser_error("打开平台页面失败", exc, retryable=True) from exc

    async def _check_login_or_risk(self, page: Any, *, write: bool) -> None:
        body = await self._body_text(page)
        current_url = str(getattr(page, "url", ""))
        if self._is_login_url(current_url) or self._has_any(
            body, ("请先登录", "登录后继续", "扫码登录")
        ):
            raise PlatformOperationError(
                "LOGIN_REQUIRED", "当前账号尚未登录，请先在账号浏览器窗口完成登录。"
            )
        if self._has_risk_warning(body):
            raise PlatformOperationError(
                "RISK_PAUSED", "平台页面显示安全验证或操作限制提示，请完成人工核验后再继续。"
            )
        if write and self._has_any(body, ("内容审核中", "操作频繁", "暂时无法操作")):
            raise PlatformOperationError("RISK_PAUSED", "平台显示操作受限，已暂停本次写入操作。")

    async def _body_text(self, page: Any) -> str:
        try:
            return await page.locator("body").inner_text(timeout=2500)
        except Exception:
            return ""

    async def _first_text(self, page: Any, selectors: tuple[str, ...]) -> str | None:
        for selector in selectors:
            try:
                locator = page.locator(selector).first
                if await locator.count() and await locator.is_visible():
                    value = (await locator.inner_text(timeout=1200)).strip()
                    if value:
                        return value[:2000]
            except Exception:
                continue
        return None

    async def _page_contains_any(self, page: Any, words: tuple[str, ...]) -> bool:
        return self._has_any(await self._body_text(page), words)

    async def _wait_after_write(self, page: Any) -> None:
        try:
            await page.wait_for_timeout(500)
        except Exception:
            pass

    def _remember_note_url(self, page: Any, note_url: str | None) -> None:
        if not note_url:
            return
        note_id = self._note_id_from_url(note_url)
        if not self._is_allowed_url(note_url) or not note_id:
            return
        try:
            cache = getattr(page, "_all_rbook_note_urls", None)
            if cache is None:
                cache = {}
                page._all_rbook_note_urls = cache
            cache[note_id] = note_url.split("#", 1)[0]
        except Exception:
            pass

    def _note_url(self, note_id: str, page: Any | None = None) -> str:
        try:
            parsed = urlparse(note_id)
        except ValueError as exc:
            raise PlatformOperationError("VALIDATION_ERROR", "笔记地址无效。") from exc
        if parsed.scheme:
            if not self._is_allowed_url(note_id) or self._note_id_from_url(note_id) is None:
                raise PlatformOperationError("VALIDATION_ERROR", "笔记地址不属于所选平台。")
            self._remember_note_url(page, note_id) if page is not None else None
            return note_id
        clean_id = unquote(note_id.strip().strip("/"))
        if not clean_id or len(clean_id) > 300 or any(ord(c) < 32 for c in clean_id):
            raise PlatformOperationError("VALIDATION_ERROR", "笔记 ID 无效。")
        if page is not None:
            cached = getattr(page, "_all_rbook_note_urls", {}).get(clean_id)
            if cached:
                return cached
        return self._url(f"/explore/{quote(clean_id, safe='')}")

    def _profile_url(self, user_id: str) -> str:
        value = quote(user_id.strip(), safe="")
        if not value:
            raise PlatformOperationError("VALIDATION_ERROR", "用户 ID 不能为空。")
        if user_id.startswith("https://"):
            if not self._is_allowed_url(user_id):
                raise PlatformOperationError("VALIDATION_ERROR", "用户主页地址不属于所选平台。")
            return user_id
        return self._url(self.profile_path.format(user_id=value))

    def _conversation_url(self, conversation_id: str) -> str:
        return self._url(
            f"{self.conversation_path}?conversation_id={quote(conversation_id, safe='')}"
        )

    def _url(self, path: str) -> str:
        return urljoin(self.base_url.rstrip("/") + "/", path.lstrip("/"))

    def _is_allowed_url(self, value: str) -> bool:
        try:
            parsed = urlparse(value)
            return (
                parsed.scheme == "https"
                and parsed.hostname in self.allowed_hosts
                and parsed.username is None
                and parsed.password is None
                and parsed.port in (None, 443)
            )
        except ValueError:
            return False

    def _note_id_from_url(self, url: str) -> str | None:
        match = re.search(r"/(?:explore|discovery/item)/([^/?#]+)", url)
        return unquote(match.group(1)) if match else None

    def _user_id_from_url(self, url: str) -> str | None:
        match = re.search(r"/user/profile/([^/?#]+)", url)
        return unquote(match.group(1)) if match else None

    def _is_login_url(self, url: str) -> bool:
        return any(marker in url.lower() for marker in ("/login", "signin", "passport"))

    @staticmethod
    def _has_any(value: str, tokens: tuple[str, ...]) -> bool:
        lowered = value.lower()
        return any(token.lower() in lowered for token in tokens)

    @staticmethod
    def _has_risk_warning(body: str) -> bool:
        return BrowserPlatformAdapter._has_any(
            body,
            (
                "安全验证",
                "验证码",
                "访问异常",
                "行为异常",
                "账号异常",
                "操作频繁",
                "暂时无法操作",
                "内容审核中",
                "风险提示",
            ),
        )

    def _missing_action(self, action: str) -> PlatformOperationError:
        return PlatformOperationError(
            "PLATFORM_CHANGED", f"页面没有找到{action}，平台页面可能已更新；本次操作未确认完成。"
        )

    def _browser_error(
        self, message: str, exc: Exception, *, retryable: bool = False
    ) -> PlatformOperationError:
        name = type(exc).__name__
        code = (
            "BROWSER_UNAVAILABLE"
            if name in {"TargetClosedError", "BrowserClosedError"}
            else "PLATFORM_ERROR"
        )
        return PlatformOperationError(code, f"{message}（{name}）。", retryable=retryable)

    @property
    def selectors(self) -> dict[str, tuple[str, ...]]:
        return {
            "title": (
                "h1",
                ".note-detail-mask .title",
                ".note-content .title",
                "[class*='noteTitle']",
            ),
            "content": (".note-text", ".desc", "[class*='noteContent']", "[class*='desc']"),
            "author": (".author .name", ".user-info .name", "[class*='author'] [class*='name']"),
            "profile_name": (
                ".user-name",
                ".user-info .name",
                "[class*='profile'] [class*='name']",
                "h1",
            ),
            "profile_bio": (".user-desc", ".user-info .desc", "[class*='bio']", "[class*='desc']"),
            "publish_title": (
                "input[placeholder*='标题']",
                "textarea[placeholder*='标题']",
                "input[name='title']",
            ),
            "publish_content": (
                "textarea[placeholder*='正文']",
                "[contenteditable='true']",
                "textarea",
                "[role='textbox']",
            ),
        }

    @property
    def labels(self) -> dict[str, tuple[str, ...]]:
        return {
            "like": ("赞", "点赞", "Like"),
            "favorite": ("收藏", "Favorite"),
            "publish_submit": ("发布", "Publish"),
            "more": ("更多", "...", "More"),
            "delete": ("删除笔记", "删除", "Delete"),
            "confirm": ("确认删除", "确定", "确认", "Confirm"),
        }

    @property
    def allowed_hosts(self) -> tuple[str, ...]:
        return tuple(urlparse(host).hostname or host for host in self.allowed_platform_hosts)

    @property
    def allowed_platform_hosts(self) -> tuple[str, ...]:
        raise NotImplementedError


class XiaohongshuAdapter(BrowserPlatformAdapter):
    platform = Platform.XIAOHONGSHU
    base_url = "https://www.xiaohongshu.com"
    feed_path = "/explore"
    search_path = "/search_result?keyword="
    login_path = "/explore"
    creator_path = "https://creator.xiaohongshu.com/publish/publish?source=official"
    notification_path = "/notification"
    conversation_path = "/im/privatechat"
    profile_path = "/user/profile/{user_id}"

    @property
    def allowed_platform_hosts(self) -> tuple[str, ...]:
        return ("www.xiaohongshu.com", "xiaohongshu.com", "creator.xiaohongshu.com")


class RednoteAdapter(BrowserPlatformAdapter):
    platform = Platform.REDNOTE
    base_url = "https://www.rednote.com"
    feed_path = "/explore"
    search_path = "/search_result?keyword="
    login_path = "/explore"
    creator_path = "https://creator.rednote.com/publish/publish?source=official"
    notification_path = "/notification"
    conversation_path = "/im/privatechat"
    profile_path = "/user/profile/{user_id}"

    @property
    def allowed_platform_hosts(self) -> tuple[str, ...]:
        return ("www.rednote.com", "rednote.com", "creator.rednote.com")


def get_adapter(platform: Platform) -> PlatformAdapter:
    if platform == Platform.XIAOHONGSHU:
        return XiaohongshuAdapter()
    if platform == Platform.REDNOTE:
        return RednoteAdapter()
    raise ValueError(f"Unsupported platform: {platform}")


__all__ = ["BrowserPlatformAdapter", "RednoteAdapter", "XiaohongshuAdapter", "get_adapter"]
