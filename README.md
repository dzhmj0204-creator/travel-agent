# 智能旅行助手

一个以学习 AI Agent 开发为目标的渐进式项目。W3 已形成完整闭环：

> 浏览器输入 → 澄清 → 生成行程 → 按天修改 → MySQL 持久化 → 进程中断后从 Checkpoint 恢复

W4 在此基础上补齐本地安全边界：

> 登录鉴权 → HTTPS 会话 → 云端/本地模型切换 → 行程数据仍落 MySQL

W5 开始收敛交付：

> 26 个固定场景 → 真实服务链路 → 结构/预算/局部性断言 → 可复现报告
>
> Docker Compose 一条命令启动应用与 MySQL → 健康检查通过 → 数据卷持久化
>
> README 技术声明 → 架构说明 → 代码/测试证据逐条对照

W6 补齐上线入口：

> PWA 安装与离线页 → Caddy 自动 HTTPS → 应用不暴露宿主端口

## 当前能力

- `LangGraph` 管理需求解析、工具查询、行程生成、校验重试、意图路由、影响范围与局部重规划。
- 本地 Ollama `qwen3:8b` 提取需求、判断意图、生成行程。
- Open-Meteo 查询真实天气；高德 Web API 查询景点，无 Key 或失败时回退 `curated-static` 快照并标明来源。
- `FastAPI` 提供行程创建、续聊、恢复、快照、历史版本与 SSE 事件流。
- MySQL 8.4 保存 `users / trips / messages / runs / plans`；`plans(trip_id, version)` 唯一并 upsert。
- 官方 `langgraph-checkpoint-sqlite` 保存每个 run 的图检查点；重启后可将中断 run 恢复。
- Swiper 14.5.0 纵向整屏手账界面：首页、进度、澄清、每日页、预算与版本记录。
- 每日页支持“改这一天”和快捷指令；局部重规划保留未受影响天，版本递增并高亮变化页。
- 单用户登录：scrypt 密码哈希、签名会话 Cookie、登录失败限流、退出登录。
- 本地 HTTPS：自签证书、Secure Cookie、HSTS 与 CSP 等安全响应头。
- 云端模型：OpenAI 兼容协议，内置 OpenAI / DeepSeek / Moonshot / 通义（DashScope）预设。
- 端到端评估：26 个固定场景覆盖需求理解、计划质量、多轮对话与故障恢复；
  默认离线执行，产出 Markdown/JSON 报告。
- Docker Compose：应用与 MySQL 一条命令启动，应用仅绑定 `127.0.0.1:8010`，
  MySQL 不暴露宿主端口，Checkpoint 与登录凭据保存在持久卷。
- PWA：应用清单、Service Worker、192/512/maskable 图标；静态资源 cache-first，
  导航 network-first，断网回退到离线页，行程 API 不进入缓存。
- 生产入口：Caddy 反向代理负责自动证书与 SSE 无缓冲转发，应用容器不映射宿主端口；
  会话 Cookie 可通过 `SESSION_COOKIE_SECURE` 在 TLS 终止后保持 `Secure`。
- 湖蓝绿视觉：湖景照片主视觉、深湖预算卡、雾白玻璃卡片，桌面与手机均已调整。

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
- 评估场景：`src/travel_agent/evaluation/`，测试入口：`tests/e2e/`
- 容器部署：`deploy/docker-compose.yml`、`deploy/Dockerfile`、`deploy/schema.sql`
- 生产入口：`deploy/docker-compose.prod.yml`、`deploy/Caddyfile`、
  `deploy/Caddyfile.local`、`scripts/setup_prod_env.ps1`
- PWA：`web/manifest.webmanifest`、`web/sw.js`、`web/offline.html`、
  `web/assets/icons/`
- MySQL 便携版：`D:\Codex\mysql`
- Checkpoint：`D:\Codex\travel-agent\checkpoints.sqlite`
- 验收截图：`D:\Codex\travel-agent\screenshots`

## 环境要求

- Windows + PowerShell
- Python 3.12
- `uv`
- Ollama，以及 `qwen3:8b`
- MySQL 8.4 便携 ZIP（已解压到 `D:\Codex\mysql`；需要 VC++ 2015–2022 x64 运行库）
- 可选：Docker Desktop（使用容器部署时需要，Linux 容器模式）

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

### 登录与会话

生成随机密码（只显示一次）并写入 scrypt 哈希与会话签名密钥：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_auth.ps1
```

也可以指定自己的密码并立即重置：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_auth.ps1 -Password "your-strong-password"
```

默认用户名为 `traveler`。`.env` 只保存哈希，不保存明文密码；请记录首次输出的随机密码。

### 本地 HTTPS

生成绑定 `localhost / 127.0.0.1 / ::1` 的自签证书，写入 `D:\Codex\travel-agent\certs`：

```powershell
uv run python scripts/generate_cert.py
```

然后在 `.env` 中确认：

```dotenv
HTTPS_ENABLED=true
HTTPS_PORT=8443
```

浏览器首次打开会提示证书不受信任；这是本机自签证书的预期行为，选择继续访问即可。若暂不启用 HTTPS，把 `HTTPS_ENABLED` 改为 `false`。

### MySQL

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

### Docker Compose 一键启动

不依赖本机 Python、`uv` 或便携 MySQL：

```powershell
docker compose -f deploy/docker-compose.yml up -d --build
docker compose -f deploy/docker-compose.yml ps
Invoke-RestMethod http://127.0.0.1:8010/health
```

首次启动会自动生成登录密码，读取方式：

```powershell
docker compose -f deploy/docker-compose.yml exec app cat /data/docker-password.txt
```

默认用户名为 `traveler`，网页入口 <http://127.0.0.1:8010/login>。
停止用 `docker compose -f deploy/docker-compose.yml down`（保留数据卷）；
`down -v` 会清空 MySQL 与 Checkpoint。完整说明见 `docs/deployment.md`。

### 生产入口（Caddy + 自动 HTTPS）

准备好域名与服务器后，生成配置并启动：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_prod_env.ps1 `
  -SiteAddress travel.example.com
docker compose --env-file deploy/.env.prod `
  -f deploy/docker-compose.prod.yml up -d --build
```

应用只在 Compose 内网暴露 `8010`，Caddy 监听 `80/443` 并自动申请证书。
`deploy/.env.prod` 保存 compose 变量，`deploy/.env.app` 保存密码哈希与会话密钥；
两者都已 gitignore。本机可用 `deploy/Caddyfile.local` 和备用端口验收，
详见 `docs/deployment.md`。

## 运行服务

```powershell
uv run python scripts/run_server.py
```

启动器会读取 `.env`：`HTTPS_ENABLED=true` 时使用 `8443` 与自签证书，否则退回 HTTP `8010`。也可以直接指定参数：

```powershell
uv run uvicorn travel_agent.api.app:app --host 127.0.0.1 --port 8010
```

打开：

- 网页：<https://127.0.0.1:8443/>（HTTP 模式为 <http://127.0.0.1:8010/>）
- 登录：<https://127.0.0.1:8443/login>
- OpenAPI：<https://127.0.0.1:8443/docs>（需登录）
- 健康检查：<https://127.0.0.1:8443/health>（公开、不调用模型）

如果 `.env` 中没有 `DATABASE_URL`，应用会退回进程内存储，便于离线测试；重启会丢数据是预期行为。

## 云端模型

内置预设：`openai`、`deepseek`、`moonshot`、`dashscope`/`qwen`，以及自定义 `openai_compatible`（必须提供 `LLM_BASE_URL`）。配置脚本会安全提示输入 Key，不把 Key 打印到终端：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\configure_llm.ps1 -Provider deepseek -Model deepseek-chat
```

切换回本机 Ollama：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\configure_llm.ps1 -Provider ollama -Model qwen3:8b -BaseUrl http://127.0.0.1:11434
```

连通性检查（会真实调用一次模型，只返回 `{"ok": true}`）：

```powershell
uv run python scripts/check_llm.py
```

云端请求走 `/chat/completions`，默认开启 `response_format={"type":"json_object"}`；若某个兼容服务不支持，设置 `LLM_JSON_MODE=false`。密钥只存在 `.env`，不会进入前端或健康检查。

## HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/login` | 登录页 |
| `POST` | `/auth/login` | 校验密码并写入签名会话 Cookie |
| `POST` | `/auth/logout` | 清除会话 |
| `POST` | `/trips` | 创建行程并异步启动，返回 `202 {trip_id, run_id, status}` |
| `POST` | `/trips/{id}/messages` | 继续对话或修改行程；已有运行中任务返回 `409` |
| `POST` | `/trips/{id}/resume` | 恢复最近中断/失败的运行 |
| `GET` | `/trips/{id}` | 当前快照、版本、消息、警告、可恢复状态 |
| `GET` | `/trips?limit=20` | 最近行程 |
| `GET` | `/trips/{id}/plans` | 历史版本与变化天 |
| `GET` | `/trips/{id}/events?run_id=...` | SSE 事件流 |

除 `/login`、`/auth/login`、`/health` 与 `/static/*` 外，HTML、API、OpenAPI 与 SSE 都要求登录；未登录 API 返回 `401`，页面请求跳转到 `/login?next=...`。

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

默认 219 项 pytest 测试（218 通过、1 跳过）；其中评估模块含 26 个场景、437 条断言。
MySQL 契约测试需要显式开关：

```powershell
$line = Get-Content .env | Where-Object { $_ -like "DATABASE_URL=*" } | Select-Object -First 1
$env:TRAVEL_TEST_DATABASE_URL = $line.Substring(13).Replace("/travel_agent?", "/travel_agent_test?")
uv run pytest tests/integration/test_mysql_store.py -q
```

真实 MySQL 冒烟：

```powershell
uv run python scripts/mysql_smoke.py
```

离线端到端评估：

```powershell
uv run python scripts\evaluate.py --label w5-v1
```

报告默认写入 `D:\Codex\travel-agent\evaluations\<时间戳>-<标签>\`，
包含 `report.md` 与 `report.json`。评估使用脚本化模型与固定日期，
不访问网络、MySQL 或真实模型；方法与场景见 `docs/evaluation.md`。

自动测试使用 Fake LLM 与 Mock HTTP，不访问网络；认证测试覆盖登录成功/失败、限流、Cookie 属性、退出登录与安全响应头。真实端到端使用本机 Ollama，完整生成通常 20–60 秒。

## 已知边界

- 当前是本地单用户模式：只有一个账号，不做注册、找回密码或多用户权限；忘记密码用 `scripts/setup_auth.ps1` 重置。
- 本机 HTTPS 仍使用自签证书；公网入口使用 Caddy 自动证书，但目前只在本机用内部 CA
  验收，尚未在真实云主机和域名上跑过。
- 云端模型需要自行提供 API Key；未配置时 `/health` 显示 `degraded`，行程运行会给出明确错误，不会静默回退。
- 便携 MySQL 固定端口 `3307`，避免和本机其他项目的 `3306` 冲突。
- Checkpoint 使用官方 SQLite saver，MySQL 只承担业务数据。
- 高德 Key 可选；无 Key 时使用内置景点快照，结果中的 `source` 会注明来源。
- 模型输出未匹配景点证据时，计划会降级为 `degraded` 并在预算页显示警告，不会伪造证据。
- 路线仍是距离估算，不是导航级路径规划。
- 本地 Docker Compose 面向单机演示；生产 Compose 已提供反向代理与 TLS 终止，
  但仍需域名、服务器和 DNS 配置才能形成公网地址。
- 本轮不包含 PyInstaller、RAG/X4、真实支付与公网多用户部署。
- 评估覆盖编排与业务规则，不代表真实模型的语言理解质量；真实模型仍需人工抽样。

## 学习与路线

- 逐阶段复盘：`docs/learning-log.md`
- 端到端评估：`docs/evaluation.md`
- 架构说明：`docs/architecture.md`
- 技术声明证据：`docs/evidence-map.md`
- 容器部署：`docs/deployment.md`
- 视觉规范：`docs/design-system.md`
- 模块路线：`docs/roadmap.html`
