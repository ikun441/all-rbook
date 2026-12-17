# all-rbook 开发文档

## 目标与实现边界

all-rbook 将 sykuang/rednote-mcp 和 Ada-wong183/xiaohongshu-ai-life-mcp 提供的公开能力整理为一套 Python 服务。项目以 FastAPI 提供 REST、OpenAPI 和 Web 操作台，以 FastMCP 暴露 Streamable HTTP 与 stdio 工具；两种协议共用服务层。小红书与 REDnote 的页面访问由各自 URL 配置的 Camoufox 浏览器适配器执行。

浏览器使用 Camoufox async API 与持久化 profile。账号以平台和 UUID 作为隔离键，每个账号有自己的浏览器上下文与生命周期锁。同账号浏览器动作串行，防止导航或关闭期间交叉操作。平台操作通过网页 DOM 与用户可见控件完成，不依赖官方平台 API。页面结构与权限变化会影响可用性；真实账号端到端验证仍待完成。

## 代码边界

    src/all_rbook/
      api/          REST 路由与响应封装
      core/         配置与错误类型
      db/           SQLite 持久化
      domain/       规范化模型与领域数据
      platforms/    Camoufox 生命周期和平台页面适配器
      services/     账号、互动、风险状态、限速与审计
      mcp/          FastMCP 工具注册
      web/          静态工作台
    docs/           开发、能力和验证文档
    tests/          浏览器管理器与 API 测试

## 统一数据规范 v1

所有协议都采用 JSON 与 UTF-8。UUID 使用字符串，时间为 ISO-8601 UTC，枚举采用小写 snake_case。浏览器会话、Cookie、profile 绝对路径不属于 Account 公共对象。账号数据库只存储元数据与状态；浏览器认证资料留在该账号专属的 profile 目录。

REST 与 MCP 成功响应都使用以下封装：

```json
{
  "ok": true,
  "data": {},
  "error": null,
  "meta": {
    "request_id": "uuid",
    "platform": "xiaohongshu",
    "account_id": "uuid",
    "timestamp": "2026-12-17T00:00:00Z",
    "next_cursor": null
  }
}
```

错误时 ok 为 false、data 为 null，error 为 {code, message, retryable}。目前错误码包括 ACCOUNT_NOT_FOUND、ACCOUNT_DISABLED、LOGIN_REQUIRED、RATE_LIMITED、RISK_PAUSED、DUPLICATE_COMMENT、NOT_FOUND、VALIDATION_ERROR、PLATFORM_CHANGED、PLATFORM_ERROR、BROWSER_UNAVAILABLE、OPERATION_IN_PROGRESS、UNAUTHORIZED 和 INTERNAL_ERROR。具体错误由操作上下文决定。

主要领域对象：

- Account：id、platform、name、profile_url、enabled、login_state、browser_state、risk_state、last_checked_at、created_at、updated_at。
- Note：id、platform、account_id、author、title、content、type、images、video_url、topics、counts、liked、favorited、published_at、url。上游原始数据不通过规范响应公开。
- Comment：id、note_id、author、content、created_at、reply_to_id、replies。
- CommentHistory：本地账号与平台标识、commented/replied 类型、笔记和评论 ID、完整正文与时间。
- Notification、Conversation、Message：互动提醒、会话及消息的规范字段。
- Operation：账号、平台、action、状态、开始/结束时间、幂等键与错误摘要；不应把评论/私信正文写进操作摘要。

不同页面能提供的数据字段可能不同，空字段可为 null 或空集合。统一规范不代表平台一定有该数据。

## 接口目录

REST 前缀是 /api/v1，MCP Streamable HTTP 地址是 /mcp；服务启动器也提供 mcp-stdio。以 /docs 的 OpenAPI 为当前路由定义来源。

| 功能 | REST 路由 | MCP 工具 |
| --- | --- | --- |
| 账号管理与浏览器 | /accounts、/accounts/{id}/status、/login、/login/qr、/browser/restart、/browser/close、/session/reset | account_list、account_create、account_update、account_status、account_login、account_login_qr、account_browser_restart、account_browser_close、account_session_reset、account_delete |
| 首页动态及关键词查询 | GET /feed、POST /search | feed_list、feed_search |
| 笔记与评论 | GET /notes/{id}、GET /notes/{id}/comments、POST /comments、POST /comments/reply | note_get、note_comments、comment_create、comment_reply |
| 用户与关系 | GET /users/{id}、POST /users/search、GET /users/{id}/notes、GET /accounts/{id}/notes、POST /users/{id}/follow | user_get、user_search、user_notes、account_notes、user_follow |
| 互动、发布与媒体 | POST /notes/{id}/like、POST /notes/{id}/favorite、POST /notes/{id}/comments/{comment_id}/like、POST /notes/publish、DELETE /notes/{id}、GET /notes/{id}/images、POST /media/upload | note_like、note_favorite、comment_like、note_publish、note_delete、note_images |
| 通知与私信 | GET /notifications、GET /conversations、GET /conversations/{id}/messages、POST /messages/send | notification_list、conversation_list、conversation_messages、message_send |
| 本地记录与风险 | GET /operations、GET /risk/{id}、POST /risk/{id}/resume、GET/POST /comment-history | operation_list、risk_status、risk_resume、comment_history、comment_history_add |

POST /media/upload 接受图片或视频文件，单文件最多 200 MB，并返回服务端暂存路径；Web 工作台把该路径交给同一服务的发布接口。发布服务只接受媒体目录中的文件路径，并校验扩展名和图片/视频互斥。直接使用 MCP 时，素材要先放进 ALL_RBOOK_MEDIA_DIR。

## 写操作保护与本地评论历史

写操作由统一 Runtime 执行：检查账号状态、风控状态和幂等键；按账号应用滚动一分钟写操作限速；写入运行/完成/失败操作记录。默认上限为每账号每分钟 6 次。达到本地限额会返回可重试的 RATE_LIMITED（HTTP 429）；窗口内旧操作过期后自动恢复。平台风险提示会暂停后续写操作，并保留在账号状态中，即使普通状态刷新未再发现提示也不会自动解除。人工检查平台并处理提示后，可从账号页点“恢复写入”，或调用 POST /api/v1/risk/{account_id}/resume 并传 {"checked":true}；运行中的浏览器会先重新检查平台，仍检测到风险提示时会拒绝恢复。MCP 对应工具为 risk_resume。当前实现对已登记的写动作应用保护；维护者应确保新增互动也登记为写操作，以获得相同限速、风险门控和操作审计。

成功提交的评论和回复正文会以明文保存在 SQLite 的 comment_history 表，供本地查询与重复评论保护使用。默认情况下，一个账号对同一笔记只能通过 all-rbook 提交一条顶层评论；再次评论会返回 DUPLICATE_COMMENT。只有用户明确确认需要再次提交时，才能为 comment_create 指定 force=true。回复不受顶层评论重复限制。手工历史记录入口用于补录在其他客户端发出的评论或回复。

幂等键按账号与动作去重。幂等结果缓存会剔除 content 和 title 字段；评论历史仍完整保存评论正文。Operation 摘要中不写评论或私信正文。用户应把 SQLite 文件视为包含个人内容的数据，妥善限制本机访问、备份与删除。

## Camoufox 多账号生命周期

profile 目录由平台标识和账号 UUID 组合生成，路径不由 API 调用方指定，也不会在 Account 对象中返回。

- 登录、操作会打开或复用该账号的 Camoufox persistent context。
- 关闭、重启服务或调用浏览器 close 会结束上下文，但保留 profile 与平台登录态。
- session/reset 先关闭上下文，再删除且只删除该账号 UUID 对应的 profile 目录，随后将浏览器与登录态重置。
- 删除账号会关闭浏览器并删除账号数据库记录。SQLite 外键会级联删除关联操作记录、限速窗口和评论历史；该账号 profile 目录保留在磁盘上供人工恢复。重新建号使用新 UUID，不会自动继承旧 profile。

因此，账号删除并不等于删除登录资料；若需清除平台登录资料，应先使用会话重置，并在确认无保留需求后再删除账号。服务本身不会自动清理已删除账号留下的 profile 文件。

## 安全与配置

配置前缀为 ALL_RBOOK_，设置项示例见根目录 .env.example。默认绑定 127.0.0.1。绑定任何非 loopback 地址时必须设置 ALL_RBOOK_API_TOKEN，否则服务会拒绝启动。配置令牌后，REST 与 MCP 请求均需发送 Authorization: Bearer <token>；工作台提供令牌输入入口，令牌保存在当前浏览器 localStorage。服务不提供多用户身份与角色授权系统。

如果需要远程访问，应通过 TLS 反向代理与可信身份边界限制访问，配置强 API token 和最小化的 ALL_RBOOK_ALLOWED_HOSTS。不要把服务直接暴露在公共网络。发布素材上传到本机媒体目录，不要上传不属于账号持有者或未经授权的内容。遇到平台验证码、访问限制或风险提示时停止写操作；程序不会尝试绕过访问控制。

## 开发步骤与交付状态

1. 规格和包结构：已建立统一数据约定与 FastAPI/MCP 服务布局。
2. 持久化和账号：已建立 SQLite 账号、运行记录、限速和评论历史表，以及账号服务。
3. 浏览器运行时：已接入 Camoufox 持久化上下文、每账号隔离与 lifecycle lease/reset。
4. 平台适配：已实现两站点页面 URL 配置和基于 DOM 的读取、互动与内容操作代码；真实账号页面验证待完成。
5. 统一接口：REST 路由和 MCP 工具映射到同一 Runtime 服务。
6. Web 工作台：已实现账号、查询、互动、发布、通知、私信与活动页面；实际平台交互待账号验证。
7. 验证和交付：仓库包含 pytest、Ruff、Web JS 语法检查与 wheel 构建流程；CI 执行状态与尚未完成的真实平台验证以验证文档为准。

能力边界见 [能力矩阵](CAPABILITIES.md)，验证命令和执行状态见 [验证记录](VALIDATION.md)。
