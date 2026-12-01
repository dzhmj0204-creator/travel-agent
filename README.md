# 智能旅行助手

这是一个以学习 AI Agent 开发为目标的渐进式项目。第一阶段只实现：

> 自然语言旅行需求 → LangGraph 状态图 → 结构化需求 → 澄清或就绪

## 当前范围

- 使用 `Pydantic` 约束模型输出。
- 使用 `LangGraph` 的 State、Node 和条件边。
- 使用本地 Ollama `qwen3:8b` 提取旅行需求。
- 使用 CLI 输出结构化结果和节点轨迹。

第一阶段暂不包含工具调用、行程生成、RAG、FastAPI、SSE、MySQL、Redis 和 Docker。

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

## 运行

```powershell
uv run python -m travel_agent.cli --text "我想去杭州旅游三天，预算2000元，喜欢自然风景，不想安排太紧凑。"
```

成功解析时退出码为 `0`；需要补充信息时为 `2`；调用或解析失败时为 `1`。

## 测试

```powershell
uv run pytest -q
```

自动测试使用 Fake LLM 和 Mock HTTP，不访问网络。

## 数据流

```text
CLI 输入
  → 初始化 TripState
  → extract_request 调用 Qwen
  → Pydantic 校验 TravelRequestDraft
  → validate_request 计算缺失字段
  → 条件边
      ├─ 信息不足：ask_clarification
      ├─ 信息完整：finalize_request
      └─ 连续失败：failed
  → 输出 JSON
```
