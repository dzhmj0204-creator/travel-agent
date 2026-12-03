# 技术声明与证据对照

本表用于避免“写了但没做”。每条声明都指向当前仓库中的实现与验证；
没有自动化证据的项会明确标注为手工验收。

## 核心编排与领域

| 声明 | 实现 | 自动化证据 | 说明 |
| --- | --- | --- | --- |
| 使用 LangGraph 管理多轮与重试 | `src/travel_agent/graph/builder.py` | `tests/test_graph.py`、`tests/integration/test_graph_replan.py` | 图包含需求、工具、生成、校验、意图、局部重规划节点 |
| 需求字段有严格类型与优先级 | `src/travel_agent/domain/request.py` | `tests/test_models.py` | 缺字段按优先级追问，非法天数/预算被拒绝 |
| 相对日期以当前日期为基准 | `src/travel_agent/graph/nodes/request.py` | `tests/test_graph.py::test_relative_date_reference_is_in_system_prompt` | 防止小模型自行推算“下周五” |
| 计划结构、预算与每日节奏校验 | `src/travel_agent/domain/validators.py`、`src/travel_agent/domain/budget.py` | `tests/unit/test_validators.py`、`tests/unit/test_budget.py`、`tests/unit/test_planning_nodes.py` | 校验失败带反馈重试，超预算可降级 |
| 只重规划受影响的天 | `src/travel_agent/graph/nodes/replan.py` | `tests/integration/test_graph_replan.py` | 保留未受影响天，版本递增 |
| 问问题不改变计划 | `src/travel_agent/graph/nodes/route.py` | `tests/integration/test_graph_replan.py::test_question_does_not_change_plan`、`tests/integration/test_api.py::test_question_keeps_planned_status_and_plan_version` | 意图路由与状态断言 |

## 工具与降级

| 声明 | 实现 | 自动化证据 | 说明 |
| --- | --- | --- | --- |
| Open-Meteo 查询真实天气 | `src/travel_agent/tools/weather.py` | `tests/unit/test_weather_tool.py` | 覆盖成功、未知城市、HTTP 错误、超时、超出预报窗口 |
| 高德 Web API 查询景点 | `src/travel_agent/tools/amap_poi.py` | `tests/unit/test_amap_poi.py` | 覆盖成功、空结果、无效 Key、配额、超时、坏坐标 |
| 无 Key 或失败时回退内置景点快照 | `src/travel_agent/tools/poi.py`、`src/travel_agent/data/curated_pois.py` | `tests/unit/test_curated_poi.py`、`tests/unit/test_amap_poi.py` | 结果带 `source`，不伪装成高德数据 |
| 工具失败仍可产出降级计划 | `src/travel_agent/graph/nodes/planning.py` | `tests/unit/test_planning_graph.py::test_poi_failure_still_produces_degraded_plan` | 降级会显示警告 |

## 服务、事件与数据

| 声明 | 实现 | 自动化证据 | 说明 |
| --- | --- | --- | --- |
| FastAPI 提供创建、续聊、恢复、快照等接口 | `src/travel_agent/api/app.py`、`src/travel_agent/api/schemas.py` | `tests/integration/test_api.py` | 覆盖创建、追问续聊、冲突、404/422 |
| 后台线程执行图并推送 SSE | `src/travel_agent/services/runner.py`、`src/travel_agent/services/events.py` | `tests/unit/test_events.py`、`tests/integration/test_api.py` | 覆盖事件回放、结束、断线释放 |
| MySQL 保存业务数据 | `src/travel_agent/persistence/models.py`、`repository.py`、`migrations/` | `tests/integration/test_sql_store.py`、`tests/integration/test_mysql_store.py` | 表：`users / trips / messages / runs / plans` |
| 计划按 `(trip_id, version)` 唯一并 upsert | `src/travel_agent/persistence/repository.py` | `tests/integration/test_sql_store.py` | 版本递增不覆盖历史 |
| SQLite Checkpoint 支持中断恢复 | `src/travel_agent/services/checkpoint.py` | `tests/integration/test_checkpoint.py`、`tests/integration/test_resume_api.py` | 恢复时跳过已完成节点 |
| 节点指标与 token 统计 | `src/travel_agent/observability/` | `tests/unit/test_metrics.py` | 指标可 JSON 序列化 |

## 安全与模型

| 声明 | 实现 | 自动化证据 | 说明 |
| --- | --- | --- | --- |
| 单用户登录与 scrypt 密码哈希 | `src/travel_agent/services/auth.py`、`src/travel_agent/api/app.py` | `tests/unit/test_auth.py`、`tests/integration/test_auth_api.py` | 覆盖登录、退出、错误密码、限流 |
| 会话 Cookie 与安全响应头 | `src/travel_agent/api/middleware.py`、`src/travel_agent/config.py` | `tests/integration/test_auth_api.py` | HTTPS 下 Secure Cookie 与 HSTS |
| 本地自签 HTTPS | `src/travel_agent/services/tls.py`、`scripts/run_server.py` | `tests/unit/test_tls.py` | 证书含 localhost SAN，可复用 |
| Ollama 与 OpenAI 兼容云端模型 | `src/travel_agent/services/llm.py`、`scripts/configure_llm.ps1` | `tests/test_llm_client.py`、`tests/unit/test_openai_client.py` | 缺 Key 时健康检查 degraded |
| 凭据不进入前端 | `src/travel_agent/config.py`、`src/travel_agent/api/app.py` | `tests/integration/test_health_w4.py`、`tests/integration/test_auth_api.py` | 健康检查只返回标签与状态 |

## 评估、前端与部署

| 声明 | 实现 | 证据 | 说明 |
| --- | --- | --- | --- |
| 26 个端到端场景、437 条断言 | `src/travel_agent/evaluation/`、`scripts/evaluate.py` | `tests/e2e/test_evaluation.py`、`D:\Codex\travel-agent\evaluations\20261202-205930-w5-v2-final\report.md` | 场景覆盖需求、计划质量、多轮、故障恢复 |
| 评估默认离线且可重复 | `src/travel_agent/evaluation/fixtures.py` | `tests/e2e/test_evaluation.py::test_scenario_execution_is_repeatable` | 脚本化模型 + 固定日期，不访问网络 |
| Swiper 手账界面与每日修改 | `web/index.html`、`web/app.js`、`web/styles.css` | 手工浏览器验收截图 | 当前没有自动化浏览器 E2E，属于已知缺口 |
| Docker Compose 启动应用与 MySQL | `deploy/docker-compose.yml`、`deploy/Dockerfile`、`deploy/schema.sql` | 手工验收，见 `docs/deployment.md` | 无自动化容器测试；健康检查、登录、重启持久化已实测 |
| 自动生成并持久化容器密码 | `deploy/docker-entrypoint.sh` | 手工验收：重启后密码不变 | 密码在 `app-data:/data` |
| PWA 清单、Service Worker 与离线页 | `web/manifest.webmanifest`、`web/sw.js`、`web/offline.html` | `tests/integration/test_pwa.py`、Headless Chrome CDP 实测 | 自动测试校验路由/MIME/图标/CSP；浏览器实测 scope、离线缓存与顶层导航回退 |
| 静态资源缓存但 API 不入缓存 | `web/sw.js` | `tests/integration/test_pwa.py::test_manifest_and_service_worker_are_public` | `/static/` cache-first；导航 network-first；`/trips` 等不匹配缓存分支 |
| TLS 终止后继承认 Secure Cookie | `src/travel_agent/config.py`、`src/travel_agent/api/app.py` | `tests/integration/test_pwa.py::test_secure_cookie_can_be_enabled_behind_tls_proxy` | `SESSION_COOKIE_SECURE=true` 独立于本机 HTTPS 开关 |
| Caddy 反向代理与 SSE 无缓冲转发 | `deploy/docker-compose.prod.yml`、`deploy/Caddyfile` | 本机手工验收，见 `docs/deployment.md` | 未在真实域名/云主机签发证书；无容器自动化测试 |
