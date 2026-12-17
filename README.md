# all-rbook

all-rbook 是一个本地优先的小红书与 REDnote 多账号工作台。它以 FastAPI 提供 REST API 和 Web 操作页面，以同一业务服务注册 MCP 工具，并为每个账号使用独立的 Camoufox 持久化浏览器配置目录。支持帖子和用户查询、评论与回复、互动、发布、通知和站内消息等已接入能力。

平台操作通过 Camoufox 中的网页界面完成。项目提供本地自动化测试；小红书和 REDnote 的当前页面选择器尚未使用真实账号端到端验证，页面变化、登录要求和账号权限可能让单项操作失败。查看 [能力矩阵](docs/CAPABILITIES.md) 与 [验证记录](docs/VALIDATION.md)。

## 运行要求

- Python 3.11 或更新版本
- [uv](https://docs.astral.sh/uv/)
- 首次使用时下载 Camoufox 浏览器；扫码登录需要可见浏览器窗口或工作台中显示的二维码
- Node.js 仅在执行 Web 脚本语法检查或 CI 时需要

## 安装与启动

```

git clone https://github.com/ikun441/all-rbook.git
cd all-rbook
uv sync --extra dev
cp .env.example .env
uv run all-rbook install-browser
uv run all-rbook serve

```

打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)。

开发检查命令：

```

uv run ruff check src tests
uv run pytest
node --check src/all_rbook/web/app.js
uv build

```

## 接入方式

| 入口 | 地址或命令 | 用途 |
| --- | --- | --- |
| Web 操作台 | http://127.0.0.1:8765/ | 多账号状态、帖子/用户查询、互动、发布、通知、消息与操作记录 |
| REST API | http://127.0.0.1:8765/api/v1 | JSON API，返回统一响应封装 |
| OpenAPI 文档 | http://127.0.0.1:8765/docs | 交互式 API 参考 |
| MCP Streamable HTTP | http://127.0.0.1:8765/mcp | MCP 客户端通过 HTTP 调用工具 |
| MCP stdio | uv run all-rbook mcp-stdio | 本地 MCP 客户端通过标准输入/输出连接 |

MCP 与 REST 共用账号、平台适配器、服务和 SQLite 存储。工具名使用平台中立的 feed_search、note_get、comment_create、comment_reply 等名称；每次操作都需显式指定 account_id。

## 配置

设置可放在项目根目录 .env 中，环境变量前缀为 ALL_RBOOK_。参照 [.env.example](.env.example)。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| ALL_RBOOK_HOST | 127.0.0.1 | 监听地址；默认只接受本机连接 |
| ALL_RBOOK_PORT | 8765 | HTTP 端口 |
| ALL_RBOOK_DATA_DIR | ./data | 本地数据根目录 |
| ALL_RBOOK_DATABASE_PATH | ./data/all-rbook.sqlite3 | SQLite 数据库位置 |
| ALL_RBOOK_PROFILE_DIR | ./data/browser_profiles | 按平台和账号隔离的浏览器登录目录 |
| ALL_RBOOK_MEDIA_DIR | ./data/media | 发布素材暂存目录 |
| ALL_RBOOK_HEADLESS | false | 是否以无头模式运行浏览器 |
| ALL_RBOOK_API_TOKEN | 空 | 配置后，/api/v1/* 和 /mcp 要求 Authorization: Bearer <token>；非本机监听地址必须配置此令牌；Web 操作台可通过右上方“API 密钥”设置令牌 |
| ALL_RBOOK_ALLOWED_HOSTS | localhost,127.0.0.1 | Host 校验允许列表，逗号分隔 |
| ALL_RBOOK_ACTIONS_PER_MINUTE | 6 | 单账号每分钟写操作上限 |
| ALL_RBOOK_AUTOSTART_BROWSER | false | 浏览器自动启动设置 |

服务绑定非 loopback 地址时，启动配置必须包含 ALL_RBOOK_API_TOKEN，否则服务会拒绝启动。配置令牌后，/api/v1/* 和 /mcp 都要求 Bearer 认证。Web 操作台会把令牌保存在当前浏览器的 localStorage；仅在可信的浏览器中输入令牌。远程访问还应使用 HTTPS 反向代理和严格的 Host/Origin 允许列表；服务没有内置用户或角色系统。

## 多账号与数据保留

账号平台标识为 xiaohongshu 或 rednote。Camoufox 为每个 (platform, account_id) 创建独立的持久化 profile，同一账号浏览器操作串行执行，账号之间相互隔离。账号状态 API 不返回 profile 目录或 Cookie。

写操作默认每账号每滚动分钟最多 6 次；达到本地限额时返回可重试的 429，限额窗口过期后自动恢复。平台风险提示会暂停该账号的后续写操作；完成人工平台检查后，可在账号管理页确认并恢复写入。运行中的浏览器会在恢复前再次检查风险提示。

关闭或重启浏览器会保留该账号的 profile 和登录态。重置会话会关闭浏览器并删除该账号的 profile，清除本地登录态。删除账号会删除数据库中的账号、操作记录和评论历史，但会保留磁盘上的 UUID profile 目录供人工恢复；新建账号会获得新 ID，不会继承旧目录。评论历史会把评论和回复的完整正文保存在本地 SQLite；请保护数据库文件和备份。

发布图片或视频前，通过 Web 工作台上传素材，单文件最大 200 MB。素材仅支持 JPG、JPEG、PNG、WebP 图片或 MP4、MOV、M4V、WebM 视频，单篇笔记选择图片组或单个视频。MCP 调用需要提供 ALL_RBOOK_MEDIA_DIR 内已有文件的本机路径。

## REST 示例

新增账号：

```

curl -X POST http://127.0.0.1:8765/api/v1/accounts \
  -H 'Content-Type: application/json' \
  -d '{"platform":"xiaohongshu","name":"品牌主账号"}'

```

关键词搜索：

```

curl -X POST http://127.0.0.1:8765/api/v1/search \
  -H 'Content-Type: application/json' \
  -d '{"account_id":"<account-uuid>","query":"咖啡探店","limit":20}'

```

设置 ALL_RBOOK_API_TOKEN 后，在请求中添加 -H 'Authorization: Bearer <token>'。评论请求使用 POST /api/v1/comments，必填 account_id、note_id、content；若该账号已有该笔记的本地评论记录，默认返回 DUPLICATE_COMMENT，确认需要再次评论时可显式设置 force: true。

## 文档

- [开发文档与统一数据规范](docs/DEVELOPMENT.md)
- [能力矩阵与已知限制](docs/CAPABILITIES.md)
- [验证记录与复现命令](docs/VALIDATION.md)

上游能力参考：[sykuang/rednote-mcp](https://github.com/sykuang/rednote-mcp) 与 [Ada-wong183/xiaohongshu-ai-life-mcp](https://github.com/Ada-wong183/xiaohongshu-ai-life-mcp)。本项目提供统一接口和本地 Web 控制台；具体接入范围和限制见开发文档。
