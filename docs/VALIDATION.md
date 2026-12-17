# all-rbook 验证记录

## 本地自动化检查

在 2026-12-18（Asia/Shanghai）执行：

```text
.venv/bin/ruff check src tests
.venv/bin/python -m pytest -q
node --check src/all_rbook/web/app.js
uv build
```

结果：Ruff 通过；pytest 35 项通过；Web JavaScript 语法检查通过；wheel 与 source distribution 构建通过。测试覆盖统一响应封装、账号 CRUD、MCP 工具清单、Camoufox 生命周期锁、profile 隔离、会话重置、远程监听 token 校验、URL/重定向校验、风险暂停保留与人工恢复、滚动限流窗口恢复、风险提示扫描和重复评论 `force` 行为。pytest 有一条 Starlette/httpx `TestClient` 弃用提示。

Playwright 本地工作台冒烟检查通过：创建并删除临时账号、确认账号表显示风控状态、确认暂停账号有恢复入口，并通过人工确认恢复写入。读取 feed 时 Camoufox 未能启动，下载发布信息的 GitHub API 请求返回 404，因此这次没有验证真实平台页面操作；临时账号已删除。

## 尚未完成的验证

- 没有真实小红书账号或 REDnote 账号的登录、扫码、帖子搜索、评论、回复、点赞、关注、发布、通知和私信端到端记录；
- 当前平台适配器使用 DOM 选择器，页面结构或登录权限变化时需要在真实浏览器中更新选择器；
- 未在公网反向代理、TLS、容器多实例或高并发环境中做部署压测；
- 未验证第三方 MCP 客户端对不同版本 Streamable HTTP 协议的兼容性。

真实平台验证步骤：复制 `.env.example`，保持 `ALL_RBOOK_HEADLESS=false`，运行 `uv run all-rbook install-browser` 和 `uv run all-rbook serve`；在 Web 工作台添加两个平台账号，分别使用登录/二维码入口；先做 feed/search/note_get 读取，再逐项验证评论、回复、互动、发布和消息；每次写操作后检查平台页面与 `/api/v1/operations`。
