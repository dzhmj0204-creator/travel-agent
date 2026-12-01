# 智能旅行助手

这是一个以学习 AI Agent 开发为目标的渐进式项目。当前已闭环：

> 自然语言旅行需求 → 需求校验 → 天气/景点查询 → 结构化行程 → 预算与规则校验 → CLI 输出

## 当前范围

- 使用 `Pydantic` 约束模型输出与行程结构。
- 使用 `LangGraph` 的 State、Node、条件边和重试回路。
- 使用本地 Ollama `qwen3:8b` 提取需求、生成行程。
- 使用 Open-Meteo 查询真实天气。
- 使用高德官方 Web API 查询景点；无 Key 或失败时回退内置快照。
- 使用纯函数计算预算，并用校验器检查日期、密度、时长、餐食和住宿。
- 使用 CLI 输出结构化结果、节点轨迹和运行指标。

暂不包含路线补全、多轮局部重规划、RAG、FastAPI、SSE、MySQL、Redis 和 Docker。

## 环境要求

- Python 3.12
- `uv`
- Ollama，以及 `qwen3:8b` 模型

## 初始化

```powershell
$env:UV_CACHE_DIR = "D:\Codex\uv-cache"
$env:TEMP = "D:\Codex\temp"
$env:TMP = "D:\Codex\temp"
uv sync --python 3.12 --extra dev
Copy-Item .env.example .env
```

如果需要真实景点数据，在 [lbs.amap.com](https://lbs.amap.com/) 创建「Web 服务」Key，并写入 `.env`：

```text
AMAP_API_KEY=你的Key
```

不配置 Key 时自动使用 `src/travel_agent/data/curated_pois.py` 的内置景点快照，结果中的 `source` 会标明 `curated-static`。

## 运行

只解析需求（阶段 1 行为，速度快）：

```powershell
uv run python -m travel_agent.cli --text "我想去杭州旅游三天，预算2000元，喜欢自然风景，不想安排太紧凑。"
```

生成完整行程（会调用真实天气、景点和模型，通常需要 20–60 秒）：

```powershell
uv run python -m travel_agent.cli --text "2026年12月2日去杭州旅游三天，预算2000元，喜欢自然风景，不想安排太紧凑。" --plan
```

退出码：成功或降级成功为 `0`；需要补充信息为 `2`；调用、校验或规划失败为 `1`。

## 测试

```powershell
uv run pytest -q
```

自动测试使用 Fake LLM 和 Mock HTTP，不访问网络。

## 数据流

```text
CLI 输入
  → extract_request 调用 Qwen 提取需求
  → validate_request 校验字段完整性
  → 条件边
      ├─ 信息不足：ask_clarification
      └─ 信息完整：query_tools（天气 + 景点并发）
  → generate_itinerary 生成 ItineraryDraft
  → enrich_itinerary 用景点证据补齐坐标
  → validate_itinerary 业务规则 + 预算
  → 条件边
      ├─ 阻断错误/超预算且次数未用尽：带反馈重试
      ├─ 阻断错误用尽：plan_failed
      └─ 通过：finalize_plan 组装 TripPlan
  → 输出 JSON（可选包含 metrics）
```

## 已知边界

- 模型两次仍无法生成合法行程时返回 `failed`，不会用模板伪造成功。
- 超预算但结构合法时返回 `degraded` 计划，并在 `warnings` 中标注超支金额。
- 路线只做距离估算，尚未自动补全到每日行程；属于下一阶段。
- Token 用量目前记录为 0，因为 Ollama 适配器尚未暴露 usage。
