# 智能旅行助手

一个以学习 AI Agent 开发为目标的渐进式项目。W3 已形成完整闭环：

> 浏览器输入 → 澄清 → 生成行程 → 按天修改 → MySQL 持久化 → 进程中断后从 Checkpoint 恢复

## 当前能力

- `LangGraph` 管理需求解析、工具查询、行程生成、校验重试、意图路由、影响范围与局部重规划。
- 本地 Ollama `qwen3:8b` 提取需求、判断意图、生成行程。
- Open-Meteo 查询真实天气；高德 Web API 查询景点，无 Key 或失败时回退 `curated-static` 快照并标明来源。
- `FastAPI` 提供行程创建、续聊、恢复、快照、历史版本与 SSE 事件流。
- MySQL 8.4 保存 `users / trips / messages / runs / plans`；`plans(trip_id, version)` 唯一并 upsert。
- 官方 `langgraph-checkpoint-sqlite` 保存每个 run 的图检查点；重启后可将中断 run 恢复。
- Swiper 14.5.0 纵向整屏手账界面：首页、进度、澄清、每日页、预算与版本记录。
- 每日页支持“改这一天”和快捷指令；局部重规划保留未受影响天，版本递增并高亮变化页。

## 架构

```text
浏览器（web/ + Swiper）
  │ POST /trips、/messages、/resume；GET /events（SSE）
  ▼
FastAPI（api/app.py）
  ▼
TripService ── TripRunner（后台线程）
  │                 │
  │                 ├─ LangGraph（graph/builder.py）
  │                 │    ├─ 需求/澄清
  │                 │    ├─ 意图路由 → 影响范围 → 局部重规划
  │                 │    └─ 工具、生成、校验、版本
  │                 │
  │                 ├─ SQLite Checkpoint（按 run_id 作为 thread_id）
  │                 └─ SSE EventChannel（500 条缓冲、断线回放、心跳）
  ▼
MySQL（SQLAlchemy 2 + Alembic）
```

## 目录与本地数据

- 业务表结构：`src/travel_agent/persistence/models.py`
- SQL 仓储：`src/travel_agent/persistence/repository.py`
- Alembic：`migrations/`，手工建库脚本：`deploy/schema.sql`
- 前端：`web/`，Swiper 本地 vendored 在 `web/vendor/swiper/`
- MySQL 便携版：`D:\Codex\mysql`
- Checkpoint：`D:\Codex\travel-agent\checkpoints.sqlite`
- 验收截图：`D:\Codex\travel-agent\screenshots`

## 环境要求

- Windows + PowerShell
- Python 3.12
- `uv`
- Ollama，以及 `qwen3:8b`
- MySQL 8.4 便携 ZIP（已解压到 `D:\Codex\mysql`；需要 VC++ 2015–2022 x64 运行库）

所有临时文件、缓存和运行数据默认写入 D 盘：

```powershell
$env:UV_CACHE_DIR = "D:\Codex\uv-cache"
$env:TEMP = "D:\Codex\temp"
$env:TMP = "D:\Codex\temp"
```

## 初始化

```powershell
uv sync --python 3.12 --extra dev
Copy-Item .env.example .env   # 已有 .env 时不要覆盖
```

首次启动本地 MySQL（会初始化数据目录、生成随机的 root 与应用密码、写入 `.env`、执行 Alembic）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\mysql_start.ps1
```

脚本特性：

- 只监听 `127.0.0.1:3307`；不注册 Windows 服务。
- 数据目录 `D:\Codex\mysql\data`，错误日志 `D:\Codex\mysql\logs`。
- 应用密码写入被 gitignore 的 `.env`，root 密码写入 `D:\Codex\mysql\.root-password`。
- 同时创建 `travel_agent` 与 `travel_agent_test` 数据库。

停止：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\mysql_stop.ps1
```

单独执行迁移：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\db_upgrade.ps1
```

## 运行服务

```powershell
uv run uvicorn travel_agent.api.app:app --host 127.0.0.1 --port 8010
```

打开：

- 网页：<http://127.0.0.1:8010/>
- OpenAPI：<http://127.0.0.1:8010/docs>
- 健康检查：<http://127.0.0.1:8010/health>（不调用模型）

如果 `.env` 中没有 `DATABASE_URL`，应用会退回进程内存储，便于离线测试；重启会丢数据是预期行为。

## HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/trips` | 创建行程并异步启动，返回 `202 {trip_id, run_id, status}` |
| `POST` | `/trips/{id}/messages` | 继续对话或修改行程；已有运行中任务返回 `409` |
| `POST` | `/trips/{id}/resume` | 恢复最近中断/失败的运行 |
| `GET` | `/trips/{id}` | 当前快照、版本、消息、警告、可恢复状态 |
| `GET` | `/trips?limit=20` | 最近行程 |
| `GET` | `/trips/{id}/plans` | 历史版本与变化天 |
| `GET` | `/trips/{id}/events?run_id=...` | SSE 事件流 |

SSE 事件为 `node_start / node_end / token / error / done`，带自增 `id`；支持 `Last-Event-ID` 回放，每 15 秒发送心跳。`token` 只传生成字符数，不把模型原始 JSON 铺到界面。

局部修改示例：

```text
把第2天改轻松一点，少走路，多留时间喝茶。
```

成功后返回 `plan_version+1`、`changed_days=[1]`，未受影响天逐字段不变。

## 测试

```powershell
uv run pytest -q
uv run python -m compileall -q src tests scripts
```

默认 184 项测试；MySQL 契约测试需要显式开关：

```powershell
$line = Get-Content .env | Where-Object { $_ -like "DATABASE_URL=*" } | Select-Object -First 1
$env:TRAVEL_TEST_DATABASE_URL = $line.Substring(13).Replace("/travel_agent?", "/travel_agent_test?")
uv run pytest tests/integration/test_mysql_store.py -q
```

真实 MySQL 冒烟：

```powershell
uv run python scripts/mysql_smoke.py
```

自动测试使用 Fake LLM 与 Mock HTTP，不访问网络；真实端到端使用本机 Ollama，完整生成通常 20–60 秒。

## 已知边界

- 当前是本地单用户模式，不做登录鉴权，默认只绑定 `127.0.0.1`。
- 便携 MySQL 固定端口 `3307`，避免和本机其他项目的 `3306` 冲突。
- Checkpoint 使用官方 SQLite saver，MySQL 只承担业务数据。
- 高德 Key 可选；无 Key 时使用内置景点快照，结果中的 `source` 会注明来源。
- 模型输出未匹配景点证据时，计划会降级为 `degraded` 并在预算页显示警告，不会伪造证据。
- 路线仍是距离估算，不是导航级路径规划。
- 本轮不包含 Docker、PyInstaller、RAG/X4、真实支付与多用户权限。

## 学习与路线

- 逐阶段复盘：`docs/learning-log.md`
- 模块路线：`docs/roadmap.html`
