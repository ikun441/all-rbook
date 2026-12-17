(() => {
  const API = '/api/v1';
  const TOKEN_KEY = 'all-rbook-api-token';
  const state = { accounts: [], activeAccountId: '', accountEpoch: 0, noteRequestId: 0, activeNoteId: '', conversationRequestId: 0, page: 'overview', previousPage: 'search', activeNote: null, activeConversation: null, commentLikes: new Map(), followedUsers: new Set(), qrAccountId: '', qrRequestId: 0, toastTimer: null };
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const escapeHTML = (value = '') => String(value).replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
  const text = (value, fallback = '—') => value === null || value === undefined || value === '' ? fallback : String(value);
  const shortId = (value = '') => String(value).slice(0, 8);
  const initials = (name = '') => [...String(name).trim()][0] || 'R';
  const safeHttpUrl = (value) => { try { const url = new URL(value, window.location.href); return ['http:', 'https:'].includes(url.protocol) ? url.href : '#'; } catch { return '#'; } };
  const platformName = (value) => value === 'rednote' ? 'REDnote' : '小红书';
  const activeAccount = () => state.accounts.find((account) => account.id === state.activeAccountId);
  const accountSnapshot = () => ({ id: state.activeAccountId, epoch: state.accountEpoch });
  const isCurrent = (snapshot) => snapshot.id === state.activeAccountId && snapshot.epoch === state.accountEpoch;
  const isCurrentNote = (snapshot, noteRequestId, noteId) => isCurrent(snapshot) && state.page === 'note-detail' && state.noteRequestId === noteRequestId && state.activeNoteId === noteId && Boolean(state.activeNote);
  const toast = (message, isError = false) => {
    const node = document.createElement('div'); node.className = `toast${isError ? ' error' : ''}`; node.textContent = message;
    $('#toast-region').append(node); window.setTimeout(() => node.remove(), 3600);
  };
  const tokenHeaders = () => {
    const token = localStorage.getItem(TOKEN_KEY);
    return token ? { Authorization: `Bearer ${token}` } : {};
  };
  const request = async (path, options = {}) => {
    const response = await fetch(`${API}${path}`, { ...options, headers: { 'Content-Type': 'application/json', ...tokenHeaders(), ...(options.headers || {}) } });
    let body;
    try { body = await response.json(); } catch { body = { ok: response.ok, data: null }; }
    if (!response.ok || body?.ok === false) {
      const error = new Error(body?.error?.message || body?.detail || `请求失败 (${response.status})`);
      error.code = body?.error?.code || body?.code || '';
      throw error;
    }
    return body?.data ?? body;
  };
  const normalizeList = (data, ...keys) => {
    if (Array.isArray(data)) return data;
    for (const key of keys) if (Array.isArray(data?.[key])) return data[key];
    return [];
  };
  const accountParam = (id = state.activeAccountId) => id ? `account_id=${encodeURIComponent(id)}` : '';
  const requireAccount = (accountId = state.activeAccountId) => {
    if (!accountId) { toast('请先选择一个账号', true); return false; }
    const account = state.accounts.find((item) => item.id === accountId);
    if (!account?.enabled) { toast('当前账号已停用，请在账号管理中启用', true); return false; }
    return true;
  };
  function clearAccountScopedViews() {
    state.activeNote = null; state.activeNoteId = ''; state.activeConversation = null; state.noteRequestId += 1; state.conversationRequestId += 1;
    $('#search-results').innerHTML = '<div class="empty-state">输入关键词，开始查找帖子。</div>';
    $('#search-caption').textContent = '';
    $('#user-results').innerHTML = ''; $('#user-results').hidden = true;
    $('#user-search-results').innerHTML = ''; $('#user-search-results').hidden = true;
    $('#own-notes-results').innerHTML = '<div class="empty-state">选择账号后查看自己的笔记。</div>';
    const commentHistory = $('#comment-history-list');
    if (commentHistory) commentHistory.innerHTML = '<div class="empty-state">选择账号并打开帖子后查看本地评论记录。</div>';
    $('#conversation-list').innerHTML = '<div class="empty-state">选择账号后加载会话。</div>';
    $('#conversation-detail').innerHTML = '<div class="empty-state">选择一个会话以查看消息。</div>';
    $('#note-detail-content').innerHTML = '<div class="empty-state">切换账号后，重新打开帖子查看详情。</div>';
    state.qrRequestId += 1; state.qrAccountId = '';
    $('#reply-dialog').close(); $('#qr-dialog').close();
    if (state.page === 'note-detail') switchPage(state.previousPage || 'search');
  }
  const dateLabel = (value) => {
    if (!value) return '';
    const date = new Date(value); if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat('zh-CN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }).format(date);
  };
  const accountLabel = (account) => `${escapeHTML(account.name)} · ${platformName(account.platform)}`;
  const setBusy = (button, busy, label) => { if (!button) return; button.disabled = busy; if (busy) { button.dataset.oldLabel = button.innerHTML; button.textContent = label || '处理中…'; } else if (button.dataset.oldLabel) { button.innerHTML = button.dataset.oldLabel; delete button.dataset.oldLabel; } };

  function switchPage(name) {
    if (name === 'note-detail') state.previousPage = state.page === 'note-detail' ? state.previousPage : state.page;
    state.page = name;
    $$('.page').forEach((section) => section.classList.toggle('active', section.id === `page-${name}`));
    $$('.nav-item[data-page]').forEach((item) => item.classList.toggle('active', item.dataset.page === name));
    const labels = { overview: '总览', search: '帖子查询', publish: '发布内容', notifications: '通知', messages: '站内消息', activity: '操作记录', accounts: '账号管理', 'note-detail': '帖子详情' };
    $('#page-title').textContent = labels[name] || '工作空间';
    $('#sidebar').classList.remove('open');
    if (name === 'accounts') renderAccounts();
    if (name === 'notifications') loadNotifications();
    if (name === 'activity') loadOperations();
    if (name === 'messages') loadConversations();
    if (name === 'overview') loadOverview();
    if (name === 'publish') syncPublishAccounts();
  }
  function statusBadge(value, kind) {
    const maps = {
      login_state: { logged_in: ['已登录', 'green'], logged_out: ['未登录', 'orange'], check_required: ['需检查', 'red'], unknown: ['未知', ''] },
      browser_state: { running: ['浏览器运行中', 'green'], stopped: ['浏览器已停止', ''], starting: ['启动中', 'orange'], error: ['启动异常', 'red'] },
      risk_state: { normal: ['状态正常', 'green'], paused: ['操作已暂停', 'red'], check_required: ['需要人工检查', 'orange'] },
      enabled: { true: ['已启用', 'green'], false: ['已停用', ''] },
    };
    const entry = maps[kind]?.[String(value)] || [text(value, '未知'), ''];
    return `<span class="badge ${entry[1]}"><span class="mini-dot ${entry[1] === 'green' ? 'online' : ''}"></span>${escapeHTML(entry[0])}</span>`;
  }
  function renderAccountOptions() {
    const global = $('#global-account'); const previous = state.activeAccountId;
    global.innerHTML = '<option value="">选择账号</option>' + state.accounts.map((a) => `<option value="${escapeHTML(a.id)}">${accountLabel(a)}</option>`).join('');
    if (state.accounts.some((a) => a.id === previous)) global.value = previous;
    else if (state.accounts.length) { state.activeAccountId = state.accounts[0].id; global.value = state.activeAccountId; }
    else { state.activeAccountId = ''; global.value = ''; }
    if (previous && previous !== state.activeAccountId) {
      state.accountEpoch += 1;
      clearAccountScopedViews();
    }
    syncPublishAccounts();
    renderSidebarAccounts();
  }
  function renderSidebarAccounts() {
    const host = $('#sidebar-accounts');
    if (!state.accounts.length) { host.innerHTML = '<div class="muted small">尚未添加账号</div>'; return; }
    host.innerHTML = state.accounts.map((account) => `<button class="sidebar-account" data-select-account="${escapeHTML(account.id)}"><span class="mini-dot ${account.login_state === 'logged_in' ? 'online' : ''}"></span><span>${escapeHTML(account.name)}</span><span class="platform-tag">${account.platform === 'rednote' ? 'RN' : 'XHS'}</span></button>`).join('');
    $$('[data-select-account]', host).forEach((button) => button.addEventListener('click', () => selectAccount(button.dataset.selectAccount)));
  }
  function syncPublishAccounts() {
    const select = $('#publish-account'); if (!select) return;
    const value = select.value || state.activeAccountId;
    select.innerHTML = state.accounts.filter((a) => a.enabled).map((a) => `<option value="${escapeHTML(a.id)}">${accountLabel(a)}</option>`).join('') || '<option value="">没有可用账号</option>';
    if (state.accounts.some((a) => a.id === value && a.enabled)) select.value = value;
  }
  async function loadAccounts() {
    try {
      const data = await request('/accounts'); state.accounts = normalizeList(data, 'items', 'accounts');
      renderAccountOptions(); renderAccounts();
    } catch (error) { toast(error.message, true); $('#sidebar-accounts').innerHTML = '<div class="muted small">账号加载失败</div>'; }
  }
  async function selectAccount(id) {
    if (state.activeAccountId === id) return;
    state.accountEpoch += 1; state.activeAccountId = id; clearAccountScopedViews(); $('#global-account').value = id; renderSidebarAccounts(); syncPublishAccounts();
    if (state.page === 'overview') loadOverview();
    if (state.page === 'notifications') loadNotifications();
    if (state.page === 'activity') loadOperations();
    if (state.page === 'messages') loadConversations();
    toast(`已切换到 ${activeAccount()?.name || '所选账号'}`);
  }
  async function loadOverview() {
    const snapshot = accountSnapshot();
    const stats = $('#overview-stats'); const accountCount = state.accounts.length;
    const active = state.accounts.filter((a) => a.enabled).length;
    const online = state.accounts.filter((a) => a.login_state === 'logged_in').length;
    stats.innerHTML = [
      ['账号总数', accountCount, '已添加的平台账号', '◉'],
      ['可用账号', active, '当前启用的账号', '✓'],
      ['登录正常', online, '已完成登录验证', '↗'],
      ['当前平台', activeAccount() ? platformName(activeAccount().platform) : '未选择', activeAccount()?.name || '选择一个账号', '◎'],
    ].map(([label, value, note, icon]) => `<article class="stat-card"><div class="stat-top"><span>${label}</span><span class="stat-icon">${icon}</span></div><div class="stat-value">${value}</div><div class="stat-note">${note}</div></article>`).join('');
    const host = $('#feed-list');
    if (!state.activeAccountId) { host.innerHTML = '<div class="empty-state">先添加并选择账号，再查看内容动态。</div>'; return; }
    host.innerHTML = '<div class="loading-state">正在读取内容动态…</div>';
    try {
      const data = await request(`/feed?${accountParam(snapshot.id)}&limit=9`); if (!isCurrent(snapshot)) return; renderNotes(host, normalizeList(data, 'items', 'notes', 'feed'), snapshot.id);
    } catch (error) { if (isCurrent(snapshot)) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  function noteCard(note) {
    const image = note.images?.[0] || note.cover_url || note.video?.cover_url;
    const author = note.author?.nickname || note.author_name || note.nickname || '未知作者';
    const noteId = note.id || note.note_id || note.xsec_token || '';
    const count = note.counts || {};
    const type = note.type === 'video' || note.video_url ? '视频' : note.type === 'image' || note.images?.length ? '图文' : '笔记';
    return `<article class="feed-card" data-note-id="${escapeHTML(noteId)}" tabindex="0" role="button" aria-label="打开帖子：${escapeHTML(note.title || note.content || '笔记')}">
      <div class="feed-image">${image ? `<img src="${escapeHTML(safeHttpUrl(image))}" alt="" loading="lazy" referrerpolicy="no-referrer">` : ''}<span class="type-pill">${type}</span></div>
      <div class="feed-copy"><h3>${escapeHTML(note.title || note.content || '（无标题）')}</h3><div class="feed-author"><span class="avatar">${escapeHTML(initials(author))}</span>${escapeHTML(author)}</div><div class="feed-stats"><span>♡ ${text(count.likes ?? note.likes, '0')}</span><span>评论 ${text(count.comments ?? note.comments, '0')}</span><span>${escapeHTML(dateLabel(note.published_at || note.time || note.create_time))}</span></div></div>
    </article>`;
  }
  function renderNotes(host, notes, accountId = state.activeAccountId) {
    if (!notes.length) { host.innerHTML = '<div class="empty-state">没有找到帖子。</div>'; return; }
    host.innerHTML = notes.map(noteCard).join('');
    $$('[data-note-id]', host).forEach((card) => {
      const open = () => { if (!card.dataset.noteId) { toast('该内容没有可用的帖子 ID', true); return; } loadNote(card.dataset.noteId, accountId); };
      card.addEventListener('click', open); card.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); } });
    });
  }
  async function loadSearch(query) {
    if (!requireAccount()) return;
    const snapshot = accountSnapshot();
    const host = $('#search-results'); const caption = $('#search-caption'); host.innerHTML = '<div class="loading-state">正在搜索…</div>'; caption.textContent = `正在搜索“${query}”`;
    try {
      const data = await request('/search', { method: 'POST', body: JSON.stringify({ account_id: snapshot.id, query, limit: 30 }) }); if (!isCurrent(snapshot)) return;
      const items = normalizeList(data, 'items', 'notes', 'results'); renderNotes(host, items, snapshot.id); caption.textContent = `“${query}” · 找到 ${items.length} 条结果`;
    } catch (error) { if (isCurrent(snapshot)) { caption.textContent = ''; host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; } }
  }
  async function loadUser(userId) {
    if (!requireAccount()) return;
    const snapshot = accountSnapshot();
    const host = $('#user-results'); host.hidden = false; host.innerHTML = '<div class="loading-state">正在读取用户资料与笔记…</div>';
    try {
      let normalizedId = userId;
      try {
        const profileUrl = new URL(userId);
        const parts = profileUrl.pathname.split('/').filter(Boolean);
        const profileIndex = parts.indexOf('profile');
        if (profileIndex >= 0 && parts[profileIndex + 1]) {
          normalizedId = decodeURIComponent(parts[profileIndex + 1]);
        }
      } catch { /* A plain platform user ID is already usable. */ }
      const encoded = encodeURIComponent(normalizedId);
      const [profile, notesData] = await Promise.all([
        request(`/users/${encoded}?${accountParam(snapshot.id)}`),
        request(`/users/${encoded}/notes?${accountParam(snapshot.id)}&limit=30`),
      ]);
      if (!isCurrent(snapshot)) return;
      const stats = profile.stats || {};
      const notes = normalizeList(notesData, 'items', 'notes');
      host.innerHTML = `<article class="panel" style="padding:18px;margin-bottom:16px"><p class="eyebrow">用户资料</p><h2>${escapeHTML(profile.nickname || profile.user_id || userId)}</h2><p class="muted">${escapeHTML(profile.bio || '')}</p><div class="feed-stats"><span>粉丝 ${text(stats.followers)}</span><span>关注 ${text(stats.following)}</span><span>获赞 ${text(stats.likes)}</span><a href="${escapeHTML(safeHttpUrl(profile.profile_url || '#'))}" target="_blank" rel="noopener noreferrer">打开主页 ↗</a><button class="button button-secondary" type="button" data-follow-user="${escapeHTML(profile.user_id || normalizedId)}">关注用户</button></div></article><div class="section-heading"><div><h2>用户笔记</h2><p>最近可见的公开内容</p></div></div><div id="user-note-grid" class="feed-grid"></div>`;
      renderNotes($('#user-note-grid', host), notes, snapshot.id);
      const followButton = $('[data-follow-user]', host);
      const followKey = `${snapshot.id}:${followButton.dataset.followUser}`;
      followButton.textContent = state.followedUsers.has(followKey) ? '取消关注' : '关注用户';
      followButton.addEventListener('click', () => followUser(snapshot.id, followButton.dataset.followUser, !state.followedUsers.has(followKey), followButton));
    } catch (error) { if (isCurrent(snapshot)) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  async function loadUserSearch(query) {
    if (!requireAccount()) return;
    const snapshot = accountSnapshot();
    const host = $('#user-search-results'); host.hidden = false; host.innerHTML = '<div class="loading-state">正在搜索用户…</div>';
    try {
      const data = await request('/users/search', { method: 'POST', body: JSON.stringify({ account_id: snapshot.id, query, limit: 30 }) });
      if (!isCurrent(snapshot)) return;
      const users = normalizeList(data, 'items', 'users');
      if (!users.length) { host.innerHTML = '<div class="empty-state">没有找到用户。</div>'; return; }
      host.innerHTML = users.map((user) => {
        const userId = user.user_id || user.id || ''; const key = `${snapshot.id}:${userId}`;
        return `<article class="panel user-result"><span class="list-avatar">${escapeHTML(initials(user.nickname))}</span><div class="list-main"><strong>${escapeHTML(user.nickname || userId || '用户')}</strong><p>${escapeHTML(user.bio || userId)}</p></div><button type="button" class="button button-secondary" data-open-user="${escapeHTML(userId)}">查看资料</button><button type="button" class="button button-quiet" data-follow-user="${escapeHTML(userId)}">${state.followedUsers.has(key) ? '取消关注' : '关注'}</button></article>`;
      }).join('');
      $$('[data-open-user]', host).forEach((button) => button.addEventListener('click', () => loadUser(button.dataset.openUser)));
      $$('[data-follow-user]', host).forEach((button) => button.addEventListener('click', () => {
        const key = `${snapshot.id}:${button.dataset.followUser}`;
        followUser(snapshot.id, button.dataset.followUser, !state.followedUsers.has(key), button);
      }));
    } catch (error) { if (isCurrent(snapshot)) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  async function followUser(accountId, userId, active, button) {
    const snapshot = accountSnapshot();
    if (snapshot.id !== accountId || !requireAccount(accountId)) return;
    let succeeded = false;
    setBusy(button, true, '处理中…');
    try {
      await request(`/users/${encodeURIComponent(userId)}/follow`, { method: 'POST', body: JSON.stringify({ account_id: accountId, active }) });
      if (!isCurrent(snapshot)) return;
      const key = `${accountId}:${userId}`;
      if (active) state.followedUsers.add(key); else state.followedUsers.delete(key);
      succeeded = true;
      toast(active ? '已提交关注操作' : '已提交取消关注操作');
    } catch (error) { if (isCurrent(snapshot)) toast(error.message, true); }
    finally {
      if (isCurrent(snapshot)) {
        setBusy(button, false);
        if (succeeded && button) button.textContent = active ? '取消关注' : '关注';
      }
    }
  }
  async function loadOwnNotes() {
    if (!requireAccount()) return;
    const snapshot = accountSnapshot(); const host = $('#own-notes-results'); host.innerHTML = '<div class="loading-state">正在读取自己的笔记…</div>';
    try {
      const data = await request(`/accounts/${encodeURIComponent(snapshot.id)}/notes?limit=50`);
      if (!isCurrent(snapshot)) return;
      renderNotes(host, normalizeList(data, 'items', 'notes'), snapshot.id);
    } catch (error) { if (isCurrent(snapshot)) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  function getAuthorName(note) { return note?.author?.nickname || note?.author_name || '未知作者'; }
  async function loadNote(noteId, accountId = state.activeAccountId) {
    if (accountId !== state.activeAccountId || !requireAccount(accountId)) return;
    const snapshot = { id: accountId, epoch: state.accountEpoch };
    const requestId = ++state.noteRequestId;
    state.activeNoteId = noteId; state.activeNote = null;
    switchPage('note-detail'); const host = $('#note-detail-content'); host.innerHTML = '<div class="loading-state">正在加载帖子详情…</div>';
    try {
      const [note, commentsData, historyData] = await Promise.all([
        request(`/notes/${encodeURIComponent(noteId)}?${accountParam(snapshot.id)}`),
        request(`/notes/${encodeURIComponent(noteId)}/comments?${accountParam(snapshot.id)}&limit=100`).catch((error) => ({ __error: error.message })),
        request(`/comment-history?${accountParam(snapshot.id)}&note_id=${encodeURIComponent(noteId)}&limit=100`).catch((error) => ({ __error: error.message })),
      ]);
      if (!isCurrent(snapshot) || requestId !== state.noteRequestId) return;
      state.activeNote = note; const comments = normalizeList(commentsData, 'items', 'comments');
      const history = normalizeList(historyData, 'items', 'history');
      const imageList = note.images || []; const count = note.counts || {};
      host.innerHTML = `<div class="note-detail-card"><article class="panel note-detail-main"><p class="eyebrow">${escapeHTML(platformName(note.platform || activeAccount()?.platform))} · ${escapeHTML(getAuthorName(note))}</p><h1>${escapeHTML(note.title || '帖子详情')}</h1><div class="note-content">${escapeHTML(note.content || '')}</div><div class="note-detail-media">${imageList.map((src) => `<img src="${escapeHTML(safeHttpUrl(src))}" alt="帖子图片" loading="lazy" referrerpolicy="no-referrer">`).join('')}</div><div class="feed-stats"><span>♡ ${text(count.likes, '0')}</span><span>评论 ${text(count.comments, String(comments.length))}</span><span>收藏 ${text(count.favorites, '0')}</span><span>${escapeHTML(dateLabel(note.published_at))}</span></div><div class="note-actions"><button class="button button-secondary" data-note-action="like">${note.liked === true ? '取消点赞' : '♡ 点赞'}</button><button class="button button-secondary" data-note-action="favorite">${note.favorited === true ? '取消收藏' : '☆ 收藏'}</button><a class="button button-quiet" href="${escapeHTML(safeHttpUrl(note.url || '#'))}" target="_blank" rel="noopener noreferrer">打开原帖 ↗</a></div></article><aside class="panel comments-panel"><h2>评论互动 <span class="muted">${comments.length}</span></h2><form id="comment-form" class="comment-form"><textarea name="content" required maxlength="1000" rows="2" placeholder="写一条评论…"></textarea><button class="button button-primary" type="submit">发送</button></form><div id="comments-list">${commentsData.__error ? `<div class="empty-state">${escapeHTML(commentsData.__error)}</div>` : renderCommentsHtml(comments, noteId, snapshot.id)}</div><h3 class="history-heading">本地评论记录</h3><div id="comment-history-list">${historyData.__error ? `<div class="empty-state">${escapeHTML(historyData.__error)}</div>` : renderCommentHistory(history)}</div></aside></div>`;
      $$('[data-note-action]', host).forEach((button) => button.addEventListener('click', () => reactToNote(noteId, button.dataset.noteAction)));
      $('#comment-form', host).addEventListener('submit', (event) => submitComment(event, noteId));
      $$('[data-reply-id]', host).forEach((button) => button.addEventListener('click', () => openReply(noteId, button.dataset.replyId)));
      $$('[data-like-comment]', host).forEach((button) => button.addEventListener('click', () => likeComment(snapshot.id, noteId, button.dataset.likeComment, button)));
    } catch (error) { if (isCurrent(snapshot) && requestId === state.noteRequestId) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  function renderCommentsHtml(comments, noteId, accountId = state.activeAccountId) {
    if (!comments.length) return '<div class="empty-state">还没有评论，发出第一条互动吧。</div>';
    const renderOne = (comment, nested = false) => {
      const key = `${accountId}:${noteId}:${comment.id}`; const liked = state.commentLikes.get(key) === true;
      return `<article class="comment-item${nested ? ' reply-comment' : ''}"><div class="comment-head">${nested ? '' : `<span class="avatar">${escapeHTML(initials(comment.author?.nickname))}</span>`}<strong>${escapeHTML(comment.author?.nickname || '用户')}</strong><span>${escapeHTML(dateLabel(comment.created_at))}</span></div><p>${escapeHTML(comment.content || '')}</p><div class="comment-actions"><button type="button" data-like-comment="${escapeHTML(comment.id)}">${liked ? '取消赞' : '♡ 点赞'}</button>${nested ? '' : `<button type="button" data-reply-id="${escapeHTML(comment.id)}" data-note-id="${escapeHTML(noteId)}">回复</button>`}</div>${(comment.replies || []).map((reply) => renderOne(reply, true)).join('')}</article>`;
    };
    return comments.map((comment) => renderOne(comment)).join('');
  }
  function renderCommentHistory(history) {
    if (!history.length) return '<div class="empty-state">all-rbook 尚未记录这篇笔记的评论或回复。</div>';
    return history.map((item) => `<div class="history-row"><div><strong>${item.action_type === 'replied' ? '回复' : '评论'}</strong><time>${escapeHTML(dateLabel(item.created_at))}</time></div><p>${escapeHTML(item.content || '')}</p></div>`).join('');
  }
  async function likeComment(accountId, noteId, commentId, button) {
    const snapshot = accountSnapshot(); if (snapshot.id !== accountId || !requireAccount(accountId)) return;
    const noteRequestId = state.noteRequestId; if (!isCurrentNote(snapshot, noteRequestId, noteId) || button?.disabled) return;
    const key = `${accountId}:${noteId}:${commentId}`; const active = state.commentLikes.get(key) !== true; setBusy(button, true, '处理中…');
    let succeeded = false;
    try {
      await request(`/notes/${encodeURIComponent(noteId)}/comments/${encodeURIComponent(commentId)}/like`, { method: 'POST', body: JSON.stringify({ account_id: accountId, active }) });
      if (!isCurrentNote(snapshot, noteRequestId, noteId)) return;
      state.commentLikes.set(key, active); succeeded = true; toast(active ? '评论点赞已提交' : '已提交取消评论点赞');
    } catch (error) { if (isCurrentNote(snapshot, noteRequestId, noteId)) toast(error.message, true); }
    finally {
      if (isCurrentNote(snapshot, noteRequestId, noteId)) {
        setBusy(button, false);
        if (succeeded && button) button.textContent = active ? '取消赞' : '♡ 点赞';
      }
    }
  }
  async function reactToNote(noteId, action) {
    if (!requireAccount()) return;
    const button = $(`[data-note-action="${action}"]`);
    if (button?.disabled) return;
    const snapshot = accountSnapshot();
    const noteRequestId = state.noteRequestId; if (!isCurrentNote(snapshot, noteRequestId, noteId)) return;
    const current = action === 'like' ? state.activeNote?.liked : state.activeNote?.favorited;
    const active = current !== true;
    setBusy(button, true, '处理中…');
    try { await request(`/notes/${encodeURIComponent(noteId)}/${action}`, { method: 'POST', body: JSON.stringify({ account_id: snapshot.id, active }) }); if (!isCurrentNote(snapshot, noteRequestId, noteId)) return; toast(action === 'like' ? (active ? '点赞操作已提交' : '取消点赞已提交') : (active ? '收藏操作已提交' : '取消收藏已提交')); await loadNote(noteId); }
    catch (error) { if (isCurrentNote(snapshot, noteRequestId, noteId)) toast(error.message, true); }
    finally { if (button?.isConnected) setBusy(button, false); }
  }
  async function submitComment(event, noteId) {
    event.preventDefault(); if (!requireAccount()) return;
    const snapshot = accountSnapshot(); const form = event.currentTarget; const button = $('button[type="submit"]', form); const noteRequestId = state.noteRequestId;
    if (form.dataset.submitting === 'true' || !isCurrentNote(snapshot, noteRequestId, noteId)) return;
    const content = new FormData(form).get('content').trim(); if (!content) return;
    form.dataset.submitting = 'true'; setBusy(button, true, '发送中…');
    try {
      const body = { account_id: snapshot.id, note_id: noteId, content };
      try { await request('/comments', { method: 'POST', body: JSON.stringify(body) }); }
      catch (error) {
        if (!isCurrentNote(snapshot, noteRequestId, noteId) || error.code !== 'DUPLICATE_COMMENT' || !window.confirm('all-rbook 记录到此账号已经评论过这篇笔记。仍要再次发送这条评论吗？')) throw error;
        if (!isCurrentNote(snapshot, noteRequestId, noteId)) return;
        await request('/comments', { method: 'POST', body: JSON.stringify({ ...body, force: true }) });
      }
      if (!isCurrentNote(snapshot, noteRequestId, noteId)) return;
      toast('评论已提交'); form.reset(); await loadNote(noteId);
    }
    catch (error) { if (isCurrentNote(snapshot, noteRequestId, noteId)) toast(error.message, true); }
    finally { delete form.dataset.submitting; if (form.isConnected) setBusy(button, false); }
  }
  function openReply(noteId, commentId) { const form = $('#reply-form'); form.elements.note_id.value = noteId; form.elements.comment_id.value = commentId; form.dataset.noteRequestId = String(state.noteRequestId); $('#reply-dialog').showModal(); }
  async function submitReply(event) {
    event.preventDefault(); if (!requireAccount()) return;
    const snapshot = accountSnapshot(); const form = event.currentTarget; const button = $('button[type="submit"]', form); const body = Object.fromEntries(new FormData(form)); const noteRequestId = Number(form.dataset.noteRequestId);
    if (form.dataset.submitting === 'true' || !isCurrentNote(snapshot, noteRequestId, body.note_id)) return;
    form.dataset.submitting = 'true'; setBusy(button, true, '发送中…');
    try { await request('/comments/reply', { method: 'POST', body: JSON.stringify({ ...body, account_id: snapshot.id }) }); if (!isCurrentNote(snapshot, noteRequestId, body.note_id)) return; $('#reply-dialog').close(); toast('回复已提交'); await loadNote(body.note_id); }
    catch (error) { if (isCurrentNote(snapshot, noteRequestId, body.note_id)) toast(error.message, true); }
    finally { delete form.dataset.submitting; if (form.isConnected) setBusy(button, false); }
  }
  async function loadNotifications() {
    const host = $('#notification-list'); if (!requireAccount()) { host.innerHTML = '<div class="empty-state">请先选择账号。</div>'; return; }
    const snapshot = accountSnapshot();
    host.innerHTML = '<div class="loading-state">正在读取通知…</div>';
    try {
      const data = await request(`/notifications?${accountParam(snapshot.id)}&limit=100`); if (!isCurrent(snapshot)) return; const items = normalizeList(data, 'items', 'notifications');
      host.innerHTML = items.length ? items.map((item) => `<div class="list-row"><span class="list-avatar">${escapeHTML(initials(item.actor?.nickname))}</span><div class="list-main"><strong>${escapeHTML(item.actor?.nickname || '平台通知')} · ${escapeHTML(item.kind || '互动')}</strong><p>${escapeHTML(item.content || item.text || '收到一条新通知')}</p></div><time class="list-date">${escapeHTML(dateLabel(item.created_at))}</time></div>`).join('') : '<div class="empty-state">暂无通知。</div>';
    } catch (error) { if (isCurrent(snapshot)) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  async function loadOperations() {
    const host = $('#operation-list'); if (!state.activeAccountId) { host.innerHTML = '<div class="empty-state">请先选择账号。</div>'; return; }
    const snapshot = accountSnapshot();
    host.innerHTML = '<div class="loading-state">正在读取操作记录…</div>';
    try {
      const data = await request(`/operations?${accountParam(snapshot.id)}&limit=100`); if (!isCurrent(snapshot)) return; const items = normalizeList(data, 'items', 'operations');
      host.innerHTML = items.length ? items.map((item) => { const status = text(item.status, 'unknown'); const badgeClass = status === 'failed' ? 'red' : ['succeeded', 'success', 'completed'].includes(status) ? 'green' : ''; return `<div class="list-row"><span class="list-avatar">${status === 'failed' ? '!' : '✓'}</span><div class="list-main"><strong>${escapeHTML(item.action || '账号操作')} <span class="badge ${badgeClass}">${escapeHTML(status)}</span></strong><p>${escapeHTML(item.summary || item.error_code || '操作已记录')}</p></div><time class="list-date">${escapeHTML(dateLabel(item.started_at || item.created_at))}</time></div>`; }).join('') : '<div class="empty-state">暂无操作记录。</div>';
    } catch (error) { if (isCurrent(snapshot)) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  async function loadConversations() {
    const host = $('#conversation-list'); if (!requireAccount()) { host.innerHTML = '<div class="empty-state">请先选择账号。</div>'; return; }
    const snapshot = accountSnapshot();
    host.innerHTML = '<div class="loading-state">正在读取会话…</div>';
    try {
      const data = await request(`/conversations?${accountParam(snapshot.id)}&limit=100`); if (!isCurrent(snapshot)) return; const items = normalizeList(data, 'items', 'conversations');
      if (!items.length) { host.innerHTML = '<div class="empty-state">暂无会话。</div>'; return; }
      host.innerHTML = items.map((item, index) => `<button class="conversation-item ${index === 0 ? 'active' : ''}" data-conversation="${escapeHTML(item.conversation_id)}"><span class="list-avatar">${escapeHTML(initials(item.peer?.nickname))}</span><span><strong>${escapeHTML(item.peer?.nickname || '会话')}</strong><p>${escapeHTML(item.last_message || '打开查看最近消息')}</p></span></button>`).join('');
      $$('[data-conversation]', host).forEach((button) => button.addEventListener('click', () => openConversation(button.dataset.conversation, button)));
      if (!state.activeConversation) await openConversation(items[0].conversation_id, $('[data-conversation]', host));
    } catch (error) { if (isCurrent(snapshot)) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  async function openConversation(id, button) {
    const snapshot = accountSnapshot(); const requestId = ++state.conversationRequestId; state.activeConversation = id; $$('.conversation-item').forEach((item) => item.classList.toggle('active', item === button));
    const host = $('#conversation-detail'); host.innerHTML = '<div class="loading-state">正在读取消息…</div>';
    try {
      const data = await request(`/conversations/${encodeURIComponent(id)}/messages?${accountParam(snapshot.id)}&limit=100`); if (!isCurrent(snapshot) || state.activeConversation !== id || state.conversationRequestId !== requestId) return; const messages = normalizeList(data, 'items', 'messages');
      host.innerHTML = `<div class="conversation-history">${messages.map((message) => `<div class="message-bubble ${message.direction === 'outgoing' || message.direction === 'sent' ? 'outgoing' : ''}">${escapeHTML(message.content || '')}<div class="message-time">${escapeHTML(dateLabel(message.created_at))}</div></div>`).join('') || '<div class="empty-state">暂无消息记录。</div>'}</div><form class="message-send" id="message-send-form"><input name="content" required maxlength="2000" placeholder="输入消息…" aria-label="消息内容"><button class="button button-primary" type="submit">发送</button></form>`;
      $('#message-send-form', host).addEventListener('submit', async (event) => { event.preventDefault(); const form = event.currentTarget; const submitButton = $('button[type="submit"]', form); if (form.dataset.sending === 'true' || submitButton.disabled) return; const content = new FormData(form).get('content').trim(); if (!content) return; form.dataset.sending = 'true'; setBusy(submitButton, true, '发送中…'); try { await request('/messages/send', { method: 'POST', body: JSON.stringify({ account_id: snapshot.id, conversation_id: id, content }) }); if (!isCurrent(snapshot) || state.activeConversation !== id || state.conversationRequestId !== requestId) return; toast('消息已提交'); openConversation(id, button); } catch (error) { if (isCurrent(snapshot) && state.activeConversation === id && state.conversationRequestId === requestId) toast(error.message, true); } finally { delete form.dataset.sending; if (form.isConnected) setBusy(submitButton, false); } });
    } catch (error) { if (isCurrent(snapshot) && state.activeConversation === id && state.conversationRequestId === requestId) host.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`; }
  }
  async function renderAccounts() {
    const host = $('#account-table-wrap');
    if (!state.accounts.length) { host.innerHTML = '<div class="empty-state">尚未添加账号，点击右上角添加第一个账号。</div>'; return; }
    host.innerHTML = '<table class="accounts-table"><thead><tr><th>账号</th><th>平台</th><th>登录状态</th><th>浏览器</th><th>账号状态</th><th>风控状态</th><th></th></tr></thead><tbody>' + state.accounts.map((a) => `<tr><td><div class="account-cell"><span class="account-avatar">${escapeHTML(initials(a.name))}</span><span><strong>${escapeHTML(a.name)}</strong><small>${escapeHTML(a.profile_url || `${platformName(a.platform)} 账号`)}</small></span></div></td><td>${escapeHTML(platformName(a.platform))}</td><td>${statusBadge(a.login_state, 'login_state')}</td><td>${statusBadge(a.browser_state, 'browser_state')}</td><td>${statusBadge(a.enabled, 'enabled')}</td><td>${statusBadge(a.risk_state || 'normal', 'risk_state')}</td><td><div class="table-actions"><button class="text-action" data-account-action="login" data-id="${escapeHTML(a.id)}">登录</button><button class="text-action" data-account-action="qr" data-id="${escapeHTML(a.id)}">二维码</button><button class="text-action" data-account-action="status" data-id="${escapeHTML(a.id)}">刷新</button>${a.risk_state && a.risk_state !== 'normal' ? `<button class="text-action" data-account-action="risk-resume" data-id="${escapeHTML(a.id)}">恢复写入</button>` : ''}${a.browser_state === 'running' ? `<button class="text-action" data-account-action="close" data-id="${escapeHTML(a.id)}">关闭</button>` : `<button class="text-action" data-account-action="restart" data-id="${escapeHTML(a.id)}">启动/重启</button>`}<button class="text-action" data-account-action="reset" data-id="${escapeHTML(a.id)}">重置会话</button><button class="text-action" data-account-action="edit" data-id="${escapeHTML(a.id)}">编辑</button><button class="text-action danger" data-account-action="delete" data-id="${escapeHTML(a.id)}">删除</button></div></td></tr>`).join('') + '</tbody></table>';
    $$('[data-account-action]', host).forEach((button) => button.addEventListener('click', () => handleAccountAction(button.dataset.accountAction, button.dataset.id)));
  }
  function openAccountDialog(account = null) {
    const form = $('#account-form'); form.reset(); form.elements.id.value = account?.id || '';
    $('#account-dialog-title').textContent = account ? '编辑账号' : '添加账号';
    form.elements.platform.disabled = Boolean(account); form.elements.platform.value = account?.platform || 'xiaohongshu';
    form.elements.name.value = account?.name || ''; form.elements.profile_url.value = account?.profile_url || '';
    form.elements.enabled.checked = account?.enabled ?? true;
    $('#account-dialog').showModal();
  }
  async function handleAccountAction(action, id) {
    const account = state.accounts.find((a) => a.id === id); if (!account) return;
    if (action === 'edit') { openAccountDialog(account); return; }
    if (action === 'qr') { await openLoginQr(id, account); return; }
    if (action === 'risk-resume') {
      if (!window.confirm(`请先在“${account.name}”的平台页面完成人工检查，并确认账号没有验证码或操作限制。确认后恢复写入吗？`)) return;
      const button = $(`[data-account-action="risk-resume"][data-id="${id}"]`); setBusy(button, true, '检查中…');
      try { await request(`/risk/${encodeURIComponent(id)}/resume`, { method: 'POST', body: JSON.stringify({ checked: true }) }); toast('已恢复该账号的写入操作'); await loadAccounts(); }
      catch (error) { toast(error.message, true); await loadAccounts(); }
      return;
    }
    if (action === 'reset') {
      if (!window.confirm(`重置“${account.name}”的会话将删除此账号本机保存的登录资料，需要重新扫码登录。继续吗？`)) return;
      try { await request(`/accounts/${encodeURIComponent(id)}/session/reset`, { method: 'POST', body: '{}' }); toast('本地登录资料已清除'); await loadAccounts(); }
      catch (error) { toast(error.message, true); }
      return;
    }
    if (action === 'delete') {
      if (!window.confirm(`确定删除账号“${account.name}”吗？平台上的内容不会删除；该账号的本地浏览器登录资料会保留在配置目录中。`)) return;
      try {
        await request(`/accounts/${encodeURIComponent(id)}`, { method: 'DELETE' });
        if (state.activeAccountId === id) {
          state.accountEpoch += 1;
          state.activeAccountId = '';
          clearAccountScopedViews();
        }
        await loadAccounts();
        if (state.page === 'overview') loadOverview();
        if (state.page === 'notifications') loadNotifications();
        if (state.page === 'activity') loadOperations();
        if (state.page === 'messages') loadConversations();
        toast('账号已删除');
      }
      catch (error) { toast(error.message, true); } return;
    }
    if (action === 'restart') { await restartBrowser(id); return; }
    if (action === 'close') {
      try { await request(`/accounts/${encodeURIComponent(id)}/browser/close`, { method: 'POST', body: '{}' }); toast('浏览器已关闭'); await loadAccounts(); }
      catch (error) { toast(error.message, true); }
      return;
    }
    if (action === 'login') {
      try { const result = await request(`/accounts/${encodeURIComponent(id)}/login`, { method: 'POST', body: '{}' }); toast(result?.message || '登录窗口已启动，请在浏览器中完成登录'); await loadAccounts(); }
      catch (error) { toast(error.message, true); } return;
    }
    if (action === 'status') {
      try { const result = await request(`/accounts/${encodeURIComponent(id)}/status`); toast(result?.message || `登录状态：${result?.login_state || account.login_state}`); await loadAccounts(); }
      catch (error) { toast(error.message, true); }
    }
  }
  async function submitAccount(event) {
    event.preventDefault(); const form = event.currentTarget; const values = Object.fromEntries(new FormData(form));
    const id = values.id; const body = { name: values.name, profile_url: values.profile_url || null, enabled: form.elements.enabled.checked };
    if (!id) body.platform = values.platform;
    try {
      if (id) await request(`/accounts/${encodeURIComponent(id)}`, { method: 'PATCH', body: JSON.stringify(body) });
      else await request('/accounts', { method: 'POST', body: JSON.stringify(body) });
      $('#account-dialog').close(); await loadAccounts(); toast(id ? '账号信息已更新' : '账号已添加');
    } catch (error) { toast(error.message, true); }
  }
  async function submitPublish(event) {
    event.preventDefault(); const form = event.currentTarget; const values = Object.fromEntries(new FormData(form));
    if (!values.account_id) { toast('请先选择启用的账号', true); return; }
    const button = $('button[type="submit"]', form); if (button.disabled) return;
    const files = [...form.elements.media_files.files];
    const imageExtensions = new Set(['.jpg', '.jpeg', '.png', '.webp']);
    const videoExtensions = new Set(['.mp4', '.mov', '.m4v', '.webm']);
    const mediaKinds = files.map((file) => { const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase(); return imageExtensions.has(extension) ? 'image' : videoExtensions.has(extension) ? 'video' : ''; });
    const imageFiles = mediaKinds.filter((kind) => kind === 'image');
    const videoFiles = mediaKinds.filter((kind) => kind === 'video');
    if (mediaKinds.some((kind) => !kind) || imageFiles.length > 18 || videoFiles.length > 1 || (imageFiles.length && videoFiles.length)) {
      toast('请选择受支持的 JPG、PNG、WebP 图片，或 MP4、MOV、M4V、WebM 视频；最多 18 张图片或单个视频。', true); return;
    }
    if (files.some((file) => file.size > 200 * 1024 * 1024)) {
      toast('单个媒体文件不能超过 200 MB。', true); return;
    }
    setBusy(button, true, '提交中…');
    const body = { account_id: values.account_id, title: values.title, content: values.content, images: [], topics: values.topics.split(',').map((s) => s.trim().replace(/^#/, '')).filter(Boolean) };
    try {
      for (const file of files) {
        const upload = new FormData(); upload.append('file', file);
        const response = await fetch(`${API}/media/upload`, { method: 'POST', headers: tokenHeaders(), body: upload });
        const result = await response.json();
        if (!response.ok || result?.ok === false) throw new Error(result?.error?.message || result?.detail || `文件上传失败 (${response.status})`);
        const media = result?.data ?? result;
        if (media.kind === 'video') body.video_path = media.path; else body.images.push(media.path);
      }
      await request('/notes/publish', { method: 'POST', body: JSON.stringify(body) }); toast('发布请求已提交'); $('#publish-status').textContent = '内容已提交，结果可在操作记录中查看。'; form.elements.title.value = ''; form.elements.content.value = ''; form.elements.media_files.value = ''; form.elements.topics.value = ''; }
    catch (error) { toast(error.message, true); $('#publish-status').textContent = error.message; }
    finally { setBusy(button, false); }
  }
  async function restartBrowser(id) {
    try { const result = await request(`/accounts/${encodeURIComponent(id)}/browser/restart`, { method: 'POST', body: '{}' }); toast(result?.message || '浏览器已重启'); await loadAccounts(); }
    catch (error) { toast(error.message, true); }
  }
  async function openLoginQr(id, account) {
    state.qrAccountId = id; state.qrRequestId += 1; const requestId = state.qrRequestId;
    const title = $('#qr-dialog-title'); const content = $('#qr-dialog-content'); const stateLabel = $('#qr-login-state');
    title.textContent = `${account.name} · ${platformName(account.platform)} 扫码登录`;
    content.innerHTML = '<div class="loading-state">正在打开账号浏览器并获取二维码…</div>';
    stateLabel.textContent = ''; $('#qr-retry').hidden = true; $('#qr-check-status').hidden = true;
    const dialog = $('#qr-dialog');
    if (!dialog.open) dialog.showModal();
    try {
      const result = await request(`/accounts/${encodeURIComponent(id)}/login/qr`);
      if (state.qrRequestId !== requestId || state.qrAccountId !== id || !dialog.open) return;
      if (result.image_data_url) content.innerHTML = `<img class="login-qr-image" src="${escapeHTML(result.image_data_url)}" alt="${escapeHTML(platformName(account.platform))} 登录二维码">`;
      else content.innerHTML = '<div class="empty-state">二维码当前不可用，请在账号浏览器窗口中完成登录。</div>';
      stateLabel.textContent = result.login_state === 'logged_in' ? '账号已登录' : '请使用对应平台 App 扫描二维码';
      $('#qr-retry').hidden = Boolean(result.image_data_url); $('#qr-check-status').hidden = false;
      await loadAccounts();
    } catch (error) {
      if (state.qrRequestId !== requestId || state.qrAccountId !== id || !dialog.open) return;
      content.innerHTML = `<div class="empty-state">${escapeHTML(error.message)}</div>`;
      stateLabel.textContent = '也可以在桌面浏览器窗口中继续登录';
      $('#qr-retry').hidden = false; $('#qr-check-status').hidden = false;
    }
  }
  async function checkLoginStatus(id) {
    const requestId = state.qrRequestId;
    try {
      const result = await request(`/accounts/${encodeURIComponent(id)}/status`);
      if (state.qrRequestId !== requestId || state.qrAccountId !== id || !$('#qr-dialog').open) return;
      $('#qr-login-state').textContent = result.login_state === 'logged_in' ? '已检测到登录状态' : `当前状态：${result.login_state || 'unknown'}`;
      await loadAccounts();
    } catch (error) {
      if (state.qrRequestId === requestId && state.qrAccountId === id && $('#qr-dialog').open) toast(error.message, true);
    }
  }

  document.addEventListener('click', (event) => {
    const nav = event.target.closest('[data-page]'); if (nav) switchPage(nav.dataset.page);
    const go = event.target.closest('[data-go]'); if (go) switchPage(go.dataset.go);
    const close = event.target.closest('[data-close-dialog]'); if (close) close.closest('dialog')?.close();
  });
  $('#global-account').addEventListener('change', (event) => selectAccount(event.target.value));
  $('#api-token-button').addEventListener('click', () => {
    const current = localStorage.getItem(TOKEN_KEY) || '';
    const value = window.prompt('输入 ALL_RBOOK_API_TOKEN。留空会清除已保存的令牌。', current);
    if (value === null) return;
    if (value.trim()) localStorage.setItem(TOKEN_KEY, value.trim()); else localStorage.removeItem(TOKEN_KEY);
    toast(value.trim() ? 'API 令牌已保存在此浏览器' : '已清除 API 令牌');
    loadAccounts();
  });
  $('#search-form').addEventListener('submit', (event) => { event.preventDefault(); const query = new FormData(event.currentTarget).get('query').trim(); if (query) loadSearch(query); });
  $('#user-search-form').addEventListener('submit', (event) => { event.preventDefault(); const userId = new FormData(event.currentTarget).get('user_id').trim(); if (userId) loadUser(userId); });
  $('#user-keyword-form').addEventListener('submit', (event) => { event.preventDefault(); const query = new FormData(event.currentTarget).get('query').trim(); if (query) loadUserSearch(query); });
  $('#load-own-notes').addEventListener('click', loadOwnNotes);
  $('#publish-form').addEventListener('submit', submitPublish);
  $('#account-form').addEventListener('submit', submitAccount);
  $('#reply-form').addEventListener('submit', submitReply);
  $('#add-account').addEventListener('click', () => openAccountDialog());
  $('#refresh-feed').addEventListener('click', loadOverview);
  $('#refresh-notifications').addEventListener('click', loadNotifications);
  $('#refresh-operations').addEventListener('click', loadOperations);
  $('#refresh-messages').addEventListener('click', () => { state.activeConversation = null; loadConversations(); });
  $('#back-from-note').addEventListener('click', () => switchPage(state.previousPage || 'search'));
  $('#qr-retry').addEventListener('click', () => { const account = state.accounts.find((item) => item.id === state.qrAccountId); if (account) openLoginQr(account.id, account); });
  $('#qr-check-status').addEventListener('click', () => { if (state.qrAccountId) checkLoginStatus(state.qrAccountId); });
  $('#qr-dialog').addEventListener('close', () => { state.qrRequestId += 1; state.qrAccountId = ''; });
  $('#menu-toggle').addEventListener('click', () => $('#sidebar').classList.toggle('open'));

  loadAccounts().then(() => loadOverview());
})();
