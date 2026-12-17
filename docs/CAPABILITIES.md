# all-rbook 能力矩阵

此表把两个上游项目的能力与 all-rbook 当前实现对照。代码已接入表示已有 REST/MCP/service/adapter 路径；待真实验证表示尚未使用真实平台账号确认页面选择器和权限；未实现表示当前版本没有对应任务入口。

| 能力类别 | 上游来源与代表能力 | all-rbook 当前状态 | 备注 |
| --- | --- | --- | --- |
| 账号登录 | rednote-mcp 的登录/QR/cookie reset；AI life 的登录状态与持久化 | 代码已接入，待真实验证 | Camoufox 每账号 persistent profile；提供 account_login、account_login_qr、account_session_reset、status |
| 多账号隔离 | 两个上游主要以单会话或本地会话为主 | 代码已接入，待真实验证 | profile 使用 (platform, account_id)；同账号 lease 串行，不同账号上下文独立 |
| Feed 与关键词搜帖 | rednote 的 feed/search；AI life 的搜索 | 代码已接入，待真实验证 | REST GET /feed、POST /search；当前不支持 cursor 分页和高级筛选 |
| 笔记详情与图片 | rednote 笔记详情；AI life 详情/媒体 | 代码已接入，待真实验证 | note_get、note_images；原始字段不公开 |
| 用户资料与用户笔记 | rednote profile/user notes；AI life get_my_notes 等 | 代码已接入，待真实验证 | user_get、user_search、user_notes、account_notes；搜索用户依赖页面可见搜索结果 |
| 评论列表、评论、回复 | 两个上游均提供 | 代码已接入，待真实验证 | comment_create、comment_reply；正文写入本地评论历史；顶层评论默认重复拦截，可使用 force=true |
| 帖子点赞/收藏 | rednote 与 AI life 的 like/favorite | 代码已接入，待真实验证 | 通过可见控件设置目标状态，幂等键可安全重试 |
| 评论点赞与关注 | AI life/平台页面互动扩展 | 代码已接入，待真实验证 | comment_like、user_follow；均纳入 WRITE_ACTIONS，经过账号限速、风险检查与操作审计 |
| 图文/视频发布 | rednote publish image/video；AI life publish 变体 | 代码已接入，待真实验证 | note_publish 支持图片组或单个视频；素材必须在服务媒体目录；不支持 text-card、pillow/程序绘图等上游变体 |
| 删除笔记 | AI life/delete 或平台页面操作 | 代码已接入，待真实验证 | note_delete 仅面向当前账号可操作的笔记 |
| 通知列表 | AI life notifications | 代码已接入，待真实验证 | notification_list 是一次性读取；未实现持续通知 watcher、后台轮询或未读变化推送 |
| 私信会话与消息 | AI life conversation/history/send | 代码已接入，待真实验证 | conversation_list、conversation_messages、message_send；未实现独立的消息发送历史表或 watcher |
| 操作审计 | AI life 操作历史 | 代码已接入 | SQLite operations 记录状态、摘要、幂等键和错误码；不存评论/私信正文 |
| 评论历史 | AI life comment history 与重复评论保护 | 代码已接入 | SQLite comment_history 保存完整评论/回复正文；可查询和手工补录 |
| 账号限速与风控 | AI life 限速/风险状态 | 代码已接入，待真实验证 | 每账号默认每滚动分钟 6 次写操作；限额返回可重试 429，窗口过期自动恢复；平台风险提示会粘性暂停，人工检查后可显式恢复写入 |
| 图片/视频 AI 分析 | AI life 多模态图片/视频分析工具 | 未实现 | 当前只读取和发布页面内容，不包含视觉模型、OCR、标签提取或分析结果轮询 |
| 通知 watcher | AI life 通知看门狗/持续监控 | 未实现 | 没有后台 watcher、任务调度器、Webhook 或 SSE 事件流 |
| 站内消息 read state/history | AI life 的读取状态/私信历史扩展 | 有限支持 | 可读取会话和消息；当前没有独立消息历史归档、标记已读写操作或历史检索 API |
| 拟人化闲逛/随机浏览 | AI life humanized browsing / wander | 未实现 | 当前动作是明确的单次请求，不提供随机停留、路径生成或后台闲逛 |
| 高级搜索与分页 | 上游可能提供过滤、分页、更多排序 | 有限支持 | limit 已统一；适配器遇到 cursor 会返回验证错误，返回 next_cursor: null |
| 视觉/DOM 变化诊断 | 平台页面自动化 | 代码已接入，待真实验证 | 找不到页面控件会映射为 PLATFORM_CHANGED；不保证平台改版后的选择器仍有效 |

## 当前不应宣称已完成的事项

- 没有真实小红书或 REDnote 账号的端到端截图、登录、搜索、评论和发布证据。
- 没有平台官方 API 的稳定性承诺；页面结构、登录风控、地区和账号权限会改变结果。
- 没有通知 watcher、后台异步任务/结果轮询、图片或视频 AI 分析、text-card/pillow 发布、随机闲逛、人机行为模拟策略。
- 没有跨用户身份与角色管理；API token 是服务级令牌，Web 端令牌存于浏览器 localStorage。

## 交付前建议

在目标机器安装 Camoufox 后，分别为两个平台创建测试账号，按 [验证记录](VALIDATION.md) 记录登录、Feed、搜索、详情、评论、回复、点赞、收藏、发布、删除、通知和消息结果。平台改版时优先更新 src/all_rbook/platforms/adapters.py 中的 URL、selector 和 label 表，再运行离线测试与真实账号检查。
