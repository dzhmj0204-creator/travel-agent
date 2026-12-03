# 架构说明

本文只描述当前仓库已经实现的能力，不把后续路线写成既成事实。
每条技术声明的代码与测试证据见 `docs/evidence-map.md`。

## 目标与边界

当前系统是一个本地单用户旅行助手：

- 输入自然语言旅行需求，缺信息时先追问，不凭空补齐日期、预算等关键字段。
- 生成按天行程，计算预算，标注景点来源与降级警告。
- 支持继续对话、问问题、改某一天、改预算、整体换目的地。
- 后台执行图任务，通过 SSE 推送节点进度；中断后可从 Checkpoint 恢复。
- 业务数据落 MySQL，运行检查点落 SQLite，登录与 HTTPS 提供本地安全边界。
- Docker Compose 可在本地干净环境启动应用与 MySQL。
- 网页提供 PWA 清单、Service Worker 与离线页；生产 Compose 用 Caddy 终止 TLS，
  应用与 MySQL 都不直接暴露宿主端口。

非目标：公网多用户、注册与找回密码、真实支付、导航级路径规划、
生产级高可用与监控。当前已有生产入口配置，但尚未在真实域名与云主机上线。

## 分层

```text
web/                         浏览器界面（Swiper 纵向手账）
  │ fetch / EventSource
  ▼
api/                         FastAPI 路由、请求模型、会话中间件
  ▼
services/                    TripService、TripRunner、SSE、认证、LLM、Checkpoint
  ▼
graph/                       LangGraph 状态机与节点
  ├─ nodes/request.py        需求抽取、合并、校验、澄清
  ├─ nodes/route.py          意图路由、影响范围、问答
  ├─ nodes/planning.py       工具查询、生成、校验、定稿
  └─ nodes/replan.py         局部重规划、预算重算
  ▼
domain/ + tools/             Pydantic 领域模型、天气/景点/路线工具
  ▼
persistence/                 SQLAlchemy 模型与仓储（MySQL）
```

`domain/` 不依赖 FastAPI 或数据库；`graph/` 通过协议依赖 LLM 与工具；
`services/` 负责把图、存储、事件流和 HTTP 生命周期接起来。

## 一次行程创建的执行路径

1. `POST /trips` 创建 `TripRecord` 与 `RunRecord`，返回快照。
2. `TripRunner` 在线程池中启动图，`thread_id` 使用 `run_id`。
3. 图从 `extract_request` 开始，抽取并校验需求。
4. 信息不全进入 `ask_clarification`，完整则进入 `query_tools`。
5. 工具节点并行获取天气与景点，生成节点调用 LLM，失败按策略重试。
6. 校验节点计算预算与结构问题；可修复则重试，不可修复则失败或降级。
7. `finalize_plan` 生成带版本号的计划，Runner 写回行程、消息与运行状态。
8. SSE 通道按节点发送 `node_start / node_end / token / error / done`；
   断线重连可回放缓冲区事件。

## 追问与改计划

- `mode=clarify` 时先合并补充信息，再重新校验需求。
- `mode=followup` 时先判断意图：
  - `question`：只回答，不改计划；
  - `new_trip`：提示新建行程，不覆盖当前计划；
  - `modify_plan`：分析影响范围；
  - `clarification_answer`：按追问补充处理。
- 影响范围为 `days` 时只重生成指定天，其他天保留；
  `budget` 时只重算预算；`full` 时整体重生成。
- 计划版本由存储层按 `(trip_id, version)` 递增并 upsert，前端据此高亮变化。

## 状态归属

| 状态 | 存放位置 | 说明 |
| --- | --- | --- |
| 用户、行程、消息、运行、计划 | MySQL | 业务事实来源 |
| LangGraph 检查点 | SQLite | 按 `run_id` 恢复中断执行 |
| 登录密码哈希、会话密钥 | `.env` / `.env.app` 或容器 `/data` | 不把明文密码写入数据库 |
| 容器自动生成密码 | `app-data:/data` | 首次启动生成，重启保留 |
| SSE 事件缓冲 | 进程内 | 500 条缓冲，进程退出即丢失 |
| 公开静态资源缓存 | 浏览器 Service Worker | 只缓存 `/static/`，API 与登录页不入缓存 |

## 失败语义

- 需求抽取的结构化输出连续失败：运行失败，返回明确错误。
- 模型传输错误：不重试，避免把网络故障误判为格式问题。
- 计划校验失败：在次数上限内带反馈重试；仍失败则标记失败。
- 预算超限或景点证据不足：允许产出 `degraded` 计划并附警告，不伪造证据。
- 工具失败：天气或景点可降级，来源字段标明真实来源。
- 改计划失败：保留上一版计划，不把半成品写成新版本。

## 安全边界

- 单用户登录，密码使用 scrypt 哈希；会话 Cookie 签名，
  `SESSION_COOKIE_SECURE=true` 时在 TLS 终止后仍加 `Secure`。
- 登录失败限流；认证配置缺失时 fail closed，不静默放行。
- 安全响应头包含 CSP、HSTS（HTTPS 时）、`X-Content-Type-Options` 等。
- 本地 Compose 只绑定 `127.0.0.1:8010`；生产 Compose 由 Caddy 暴露 80/443，
  app 与 MySQL 只在容器网络内可见。

## 关键取舍

- **LangGraph 而不是手写 if/else**：多轮、重试、局部重规划需要显式状态与边；
  代价是状态契约和恢复语义更复杂，因此用测试固定。
- **MySQL + SQLite 双存储**：业务数据需要事务与查询，检查点使用官方 saver；
  两者职责分开，避免把运行检查点混进业务表。
- **脚本化评估而不是 LLM judge**：当前要验证编排与业务规则，确定性场景更适合
  做回归门禁；真实模型语言质量另行抽样。
- **先本地可复现，再加生产入口**：本地 Compose 保证干净环境可跑，
  生产 Compose 只增加 Caddy、TLS 与端口边界，不复制一套业务实现。

## 验证入口

```powershell
uv run pytest -q
uv run python scripts\evaluate.py --label local
docker compose -f deploy/docker-compose.yml up -d --build
Invoke-RestMethod http://127.0.0.1:8010/health
docker compose --env-file deploy/.env.prod -f deploy/docker-compose.prod.yml config
```

详细说明：

- 端到端评估：`docs/evaluation.md`
- 容器部署：`docs/deployment.md`
- 技术声明证据：`docs/evidence-map.md`
