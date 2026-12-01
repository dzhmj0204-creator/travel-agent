# 第一阶段学习记录

## 本阶段要解决的问题

用户不会永远按照固定表单填写需求。第一阶段要让系统：

1. 从自然语言中提取目的地、出发日期、天数、预算、偏好和节奏。
2. 用 Pydantic 拒绝错误结构，而不是信任模型输出。
3. 缺少必要信息时提出问题，不擅自编造。
4. 用 LangGraph 显式表达“提取 → 校验 → 澄清/就绪”的流程。

## 数据流

```mermaid
flowchart LR
    A[CLI 输入] --> B[TripState]
    B --> C[extract_request]
    C --> D[TravelRequestDraft]
    D --> E[validate_request]
    E -->|缺少字段| F[ask_clarification]
    E -->|字段完整| G[finalize_request]
    E -->|模型失败| H[failed]
```

## 关键概念

### TypedDict 与 Pydantic 为什么同时存在

`TripState` 描述 LangGraph 中会传递哪些键，它主要服务于类型提示和代码可读性，不在运行时自动校验普通字典。

`TravelRequestDraft` 和 `TravelRequest` 是数据边界：模型输出、外部输入、最终结果都必须经过 Pydantic 校验。

### 条件边解决了什么

如果只用一条线性链，系统无法根据“字段是否完整”选择不同路径。条件边读取 `state["status"]`，把流程路由到澄清、成功或失败节点。

### 为什么需要 Fake LLM

真实模型的输出具有不确定性，而且本地模型可能较慢。Fake LLM 让测试可以稳定覆盖完整需求、缺失字段、非法 JSON 和连续失败等分支。

## 实际运行记录

验收日期：2026-11-26。

### 离线自动测试

```text
uv run pytest -q
..................                                                       [100%]
```

共 18 项测试通过。测试不访问真实 Ollama，使用 Fake LLM 和 `httpx.MockTransport`。

### 真实 Qwen 场景

1. 输入：`我想去杭州旅游三天，预算2000元，喜欢自然风景，不想安排太紧凑。`
   - 状态：`needs_clarification`
   - 缺失字段：`start_date`
   - 提取结果：杭州、3 天、2000 元、自然风景、`relaxed`
   - 节点轨迹：`extract_request → validate_request → ask_clarification`
2. 输入：`2026年12月1日去成都4天，预算3500元，喜欢美食和博物馆，节奏正常。`
   - 状态：`ready`
   - 偏好：美食、博物馆
   - 节点轨迹：`extract_request → validate_request → finalize_request`
3. 输入：`我想出去玩。`
   - 状态：`needs_clarification`
   - 缺失字段：目的地、出发日期、旅行天数、预算
   - 系统没有编造任何旅行信息。

### 发现并修复的问题

第一次让 Qwen 解析“下周五”时，模型输出了 `2026-12-02`，而正确结果应为下一自然周的星期五 `2026-12-04`。

根因：小模型不擅长自行做日期推算。修复方式不是写死某个日期，而是在系统提示中动态提供：

- 明天
- 后天
- 本周五
- 下周一
- 下周五

同时明确要求“必须使用日期基准，不要自行心算；无法唯一确定时输出 null”。修复后真实输出为 `2026-12-04`。

## 当前完成与未完成

已完成：

- 需求草稿与严格需求的 Pydantic 模型。
- 受控偏好标签和节奏枚举。
- Ollama `/api/chat` 模型适配器。
- `think=false`、JSON Schema、温度 0 的真实调用。
- LangGraph 五节点状态图与条件边。
- CLI JSON 输出、节点轨迹和退出码。
- 18 项离线测试与 4 个真实模型场景。

尚未完成：

- 澄清后的第二轮输入合并。
- 天气、景点、路线工具。
- 行程生成与预算校验。
- 持久化、SSE、FastAPI 和局部重规划。
