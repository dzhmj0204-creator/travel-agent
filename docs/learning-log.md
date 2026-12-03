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

## W0：契约冻结与节点拆分（2026-12-01）

### 为什么先做这一步

阶段 1 的所有节点写在同一个 `nodes.py` 文件里，模块之间靠“大家都读同一个字典”协作。一个人写没问题，但四个 Agent 同时改这个文件时，冲突会比进度快。

所以在开并行之前，先做三件事：把共享文件切开、把隐含约定写成显式类型、用一个真实消费者验证这些类型不是纸上设计。

### 改了什么

1. `graph/nodes.py` 拆成 `graph/nodes/request.py`，`builder.py` 只负责接线。
2. `domain/models.py` 改名为 `domain/request.py`，和新增的 `tools.py`、`plan.py` 并列，名字能直接说明职责。
3. 新增三份契约：
   - `ToolResult`：所有工具的统一返回信封，成功和失败必须是同一形状。
   - `ItineraryDraft` / `TripPlan`：模型只生成草稿，金额由代码计算后再组装成品。
   - `TripState` 追加 `tool_results`、`itinerary`、`plan`、`plan_version`、`summary`。

### 关键设计取舍

**为什么把行程拆成草稿和成品**

如果只定义一个 `TripPlan` 且 `budget` 必填，模型就必须算钱才能产出结构化结果。这等于把最容易出错的算术交给最不擅长算术的组件。

拆成两层后：模型只填景点、餐饮、交通这些“事实性内容”；预算由 `domain/budget.py` 用代码求和；`BudgetBreakdown` 在模型层再校验一次“分项之和等于总额”，算错会直接抛错而不是悄悄展示。

**为什么天气不放进 TripPlan**

天气是工具查询结果，行程是规划结果。把天气塞进行程会让同一事实存在两份，重规划时容易出现“行程更新了但天气还是旧的”。现在天气只存在 `tool_results["weather"]`，行程只引用日期。

**为什么工具失败不抛异常**

一个城市查不到天气，不应该让整张图崩掉。所有失败都收敛成 `ToolResult(ok=False, error_code=...)`，调用方可以选择降级、跳过或提示，而不是被迫捕获一堆不同的异常类型。

### 验证结果

- `uv run pytest -q`：41 项通过。
- 真实天气冒烟（杭州 2026-12-02 至 12-04）：`ok=true`，3 天数据，`source=open-meteo`，耗时约 2.7 秒。
- CLI 端到端回归：20 条断言全部通过，覆盖完整需求、缺日期、模糊输入、相对日期四种场景。
- 相对日期不能写死断言：`下周五` 会随当天日期变化，只能校验“是星期五且不早于今天”。

### 这一阶段学到什么

**契约的价值不在“写得全”，而在“能被别人依赖”。** 一份没人使用的 Schema 只是文档；天气工具真实跑通之后，`ToolResult` 才从设想变成约束。

**并行的前提是消除共享写入点。** 拆文件不是为了好看，是为了让每个 Agent 有独占的修改范围。只要还有一个“大家都得改”的文件，并行就会退化成排队。

**测试要在正确的层次断言。** 固定日期可以逐字段比对；相对日期只能断言不变量。把会变化的期望写死，得到的是假失败。

## W1：工具、规划、上下文与观测（2026-12-01）

### 这一阶段补了哪四块能力

阶段 1 和图本身已经能跑，但它只会“读懂需求”。W1 把后续行程生成需要的四块地基先立起来，并保持互不干扰：

1. 工具层：天气、兴趣点、路线三个 Provider，以及一个统一注册表。
2. 规划层：确定性预算汇总与行程业务校验。
3. 上下文层：预算裁剪、滚动摘要、用户长期偏好。
4. 观测层：节点耗时、工具调用、Token 用量，全部可序列化。

这一阶段刻意没有把这些模块接进图。先让每块单独可测，再接线，故障范围才可控。

### 数据流

```mermaid
flowchart TB
    subgraph Tools[工具层]
        W[WeatherProvider] --> TR[ToolResult]
        P[PoiProvider] --> TR
        R[RouteProvider] --> TR
        REG[ToolRegistry] --> W
        REG --> P
        REG --> R
    end

    subgraph Planning[规划层]
        D[ItineraryDraft] --> B[compute_budget]
        B --> BB[BudgetBreakdown]
        D --> V[validate_itinerary]
        BB --> VP[validate_plan]
        V --> VP
        VP --> IS[Issue list]
    end

    subgraph Context[上下文层]
        MSG[历史消息] --> CB[ContextBuilder]
        PROF[长期偏好] --> CB
        SUM[滚动摘要] --> CB
        CB --> BUDGET[ContextBundle]
    end

    subgraph Observe[观测层]
        NODE[节点执行] --> RM[RunMetrics]
        TR --> RM
        LLM[Token 用量] --> RM
    end
```

### 关键设计

**工具失败是数据，不是控制流。**

三个工具都不向调用方抛异常，失败统一收敛成 `ToolResult(ok=False, error_code=...)`。这样图节点可以用同一个分支处理“天气查不到”，而不是为每个 Provider 写一套 `try/except`。`ToolRegistry.run_many` 负责并发，单个 Future 超时只把那一项标记为 `timeout`，其余结果照常返回。

**预算必须由代码算，不能由模型算。**

`compute_budget` 是纯函数，只从 `ItineraryDraft` 的子项累加。`BudgetBreakdown` 自己校验“分项和等于总额”和“超支金额等于 max(0, total - limit)”，所以只要对象构造成功，算术关系就已经成立。模型只负责填景点和价格，不负责求和。

**校验分两层：结构不变量和业务规则。**

`TripPlan` 只保证日期连续、天数匹配、数组非空这类结构事实；`domain/validators.py` 负责“一天超过 4 个景点”“游览加交通超过 720 分钟”“重复景点”“缺午餐晚餐”这些会随产品策略变化的规则。规则变化时只改校验器，不动模型。

**上下文预算先保硬约束，再按分数填软内容。**

角色、任务、摘要、长期偏好是不可丢的硬块；历史消息和工具证据按“关键词相关性 0.7 + 新近度 0.3”排序后贪心填入。被预算挤掉的条目计入 `dropped_items`，让“上下文被裁了多少”变成可观测事实，而不是感觉。

**摘要必须有确定性降级。**

摘要调用模型失败时返回固定前缀加截断原文，而不是让整条对话链断掉。模型是增强项，不是单点故障。

**指标从第一天就可序列化。**

`RunMetrics` 记录节点名、耗时、状态、工具调用和 Token，`to_json()` 可直接落盘或随 SSE 推送。后续接 Checkpoint 和评估时，不需要再补一套埋点格式。

### 验证结果

- `uv run pytest -q`：114 项通过。
- `uv run python -m compileall -q src tests scripts`：通过。
- 真实天气冒烟（杭州 2026-12-02 至 12-04）：`ok=true`，3 天数据，`source=open-meteo`，约 2.9 秒。
- CLI 真实回归：完整需求退出码 0；缺日期和模糊输入退出码 2；相对日期解析为 2026-12-11（星期五）。
- 所有单元测试离线运行，不访问网络和真实模型。

### 已完成 / 暂未完成

已完成：

- 天气、兴趣点、路线 Provider 与并发注册表。
- 预算汇总、行程校验、上下文预算、滚动摘要、偏好档案。
- 节点/工具/Token 指标与统一测试替身。

暂未完成：

- 图节点尚未调用工具和生成行程。
- 还没有真实的 `ItineraryDraft` 模型输出与重试链路。
- 没有持久化、Checkpoint、FastAPI、SSE、RAG。

### 这一阶段学到什么

**先让模块独立可测，再接线，调试成本会低一个量级。** 如果一上来就把四个模块塞进图，失败时很难判断是契约错了、工具错了，还是接线错了。

**“失败也是正常返回值”是一种架构选择。** 它把异常处理从每个调用点集中到统一信封，让降级策略可以在一处实现。

**确定性代码要放在模型外面。** 预算、日期连续性、超时判断这些有唯一正确答案的事情，交给纯函数比交给提示词可靠。

**上下文工程的核心是取舍，不是拼接。** 真正的设计问题是“预算不够时先丢什么”，而不是“怎么把所有内容都塞进提示词”。

## W2：真实数据驱动的行程生成闭环（2026-12-01）

### 这一阶段解决了什么

W1 的四块地基一直没接进主流程。W2 把它们串起来：

1. 需求解析通过后，并发查询天气和景点。
2. 模型根据真实证据生成 `ItineraryDraft`。
3. 代码用景点证据补齐坐标，再计算预算、执行规则校验。
4. 结构错误或超预算时，带着具体反馈重试一次。
5. 仍然超预算但结构合法时，返回 `degraded` 计划并标注超支；结构仍不合法则如实失败。

CLI 新增 `--plan`，不加时阶段 1 行为完全不变。

### 数据流

```mermaid
flowchart LR
    A[extract_request] --> B[validate_request]
    B -->|缺字段| C[ask_clarification]
    B -->|ready| D[query_tools]
    D --> E[generate_itinerary]
    E -->|Schema 失败| E
    E -->|连接失败/次数用尽| F[plan_failed]
    E --> G[enrich_itinerary]
    G --> H[validate_itinerary + 预算]
    H -->|阻断错误/超预算| E
    H -->|通过| I[finalize_plan]
```

### 关键设计

**状态不改语义，只追加字段。**

`status` 继续表示“需求是否解析成功”，新增 `plan_status` 表示“行程是否规划成功”。这样阶段 1 的输出和测试完全不受影响，CLI 也能区分 `planned` 和 `degraded`。

**重试不是把所有错误混在一起。**

- Schema 错误：带 Pydantic 的错误路径重试。
- 业务错误：带 `code + field_path + message` 重试。
- 超预算：单独处理，重试一次后允许降级返回。
- 模型连接失败：不重试，直接失败，避免无意义等待。

统一用 `plan_attempt` 计数，最多 2 次模型调用，避免嵌套循环和无限重试。

**景点数据要能解释来源。**

免费实时景点源实测都不可用：Nominatim 把“景点 杭州”匹配到郑州/北京，Overpass 三个节点超时或 502，Wikidata 返回 403。继续用它们会让“真实数据”变成假闭环。

最终采用高德官方 Web API：有 Key 时查真实 POI；没有 Key、额度不足或请求失败时回退内置快照。结果里的 `source` 明确写 `amap` 或 `curated-static`，不把兜底伪装成实时数据。

**生成侧和领域侧的 Schema 可以不同。**

领域模型故意允许空景点数组，因为 `validators` 需要能识别并报告 `E_DAY_EMPTY`。但直接把这份宽松 Schema 交给 8B 模型，它会真的输出空数组。

解决办法是在生成时复制一份 Schema，给 `attractions` 加 `minItems=1`、`meals` 加 `minItems=2`，再配一份一日示例。领域契约不变，模型收到的约束更硬。

**完整性是规划层规则，不是通用校验器规则。**

“每天必须有午餐/晚餐”“除最后一天外必须有住宿”属于产品策略，不塞进通用 `validators`。规划节点在通用校验后追加 `E_PLAN_INCOMPLETE`，让它参与重试；这样不会破坏已冻结的 9 条通用规则。

**指标要能跟着图走。**

`RunMetrics` 通过闭包注入，节点用 `metrics.node(name)` 包一层，工具结果由 `record_tool` 登记。重试时同一个节点会出现两次，正好反映真实执行轨迹。

### 真实验证过程

第一次真实运行：模型三天都没安排住宿，预算只算餐饮 600 元。系统当时把它当成 `planned`，这是错误的“成功”。

第二次真实运行：加了住宿提示后，模型又把三餐和景点全留空，校验器识别出 `E_DAY_EMPTY` 并重试，但第二次仍然为空，最终如实 `failed`。

第三次真实运行：给生成 Schema 加 `minItems`、给提示词加一日示例后成功：

- 3 天行程，第一天 1 个景点、后两天各 2 个。
- 每天午餐和晚餐齐全，前两天有住宿。
- 预算 `1340 / 2000` 元，其中餐饮 540、住宿 800。
- 景点坐标由内置快照补齐，`source=curated-static`。
- 总耗时约 29.5 秒，`plan_status=planned`。

### 验证结果

- `uv run pytest -q`：156 项通过。
- `compileall`：通过。
- 阶段 1 CLI 回归：默认输出字段和退出码不变。
- 高德 Provider：成功解析、非法 Key、配额、超时、空结果、回退均有离线测试；当前没有 `.env` 和高德 Key，因此没有声称高德真实调用已跑通。
- 真实规划冒烟：杭州三日，退出码 0，预算和住宿进入最终计划。

### 已完成 / 暂未完成

已完成：

- 天气 + 景点并发查询与统一失败信封。
- 高德 + 内置快照回退，来源可追溯。
- 行程生成、证据补全、预算、规则校验、重试和降级。
- CLI `--plan` 与节点/工具指标。

暂未完成：

- 路线工具尚未自动补全每日交通。
- 多轮对话、局部重规划、上下文裁剪。
- Token 用量仍为 0。
- MySQL/Redis/Checkpoint、FastAPI/SSE、RAG。

### 这一阶段学到什么

**“跑通”不等于“结果可用”。** 第一次真实输出退出码 0、Schema 合法，但三天没有住宿、预算 600 元。必须用业务完整性规则把这种“假成功”拦住。

**小模型需要更硬的约束，不是更长的说教。** 反复在提示词里写“必须安排景点”没有用；把 `minItems` 放进生成 Schema，再给一个具体示例，才真正改变了输出分布。

**降级必须可见。** 高德失败回退快照不是问题，问题是让人误以为数据来自高德。`source` 和 `warnings` 是诚实系统的最低成本。

**重试要有边界和分类。** 连接失败重试只是浪费时间；结构错误和超预算才值得带反馈再试一次。

---

## W3 · 服务化与数据闭环（2026-12-01）

### 这一轮交付了什么

五项成果：

1. **R1 意图路由**：`new_trip / modify_plan / question / clarification_answer` 四类输入分流。
2. **R2 影响范围**：支持“只改第 2 天”“整体换风格”“只改预算”，输出 `scope + affected_days + request_patch`。
3. **R3 局部重规划**：未受影响天逐字段保留，版本递增，预算重算并重新校验；失败保留旧计划。
4. **S1–S3 服务与界面**：FastAPI + 后台运行器 + SSE + Swiper 纵向手账页，首页、进度、澄清、每日、预算全链路可点。
5. **D1–D2 持久化与恢复**：MySQL 8.4 业务表 + Alembic + SQLAlchemy 仓储；官方 SQLite Checkpoint；重启后中断运行可恢复。

### 问题 → 原因 → 修改 → 证据

**1. 8B 把用户明确说的“第 2 天”判成整体重排。**

- 原因：模型容易把“轻松一点”理解成整体风格，且会把未修改字段也回显进 `request_patch`。
- 修改：增加确定性兜底：显式“第 N 天”优先解析；对 patch 做“只保留真正变化的字段”过滤；非法 scope 归一为需要澄清。
- 证据：真实杭州行程 trace 为 `classify_intent, analyze_scope, apply_request_patch, replan_days, enrich_itinerary, validate_replan, finalize_plan`，`changed_days=[1]`，第 1/3 天逐字段不变，版本 v1→v2。

**2. 直接杀进程后恢复会从头重跑，Checkpoint 好像没生效。**

- 原因：LangGraph 1.2 的 `durability` 默认是 `async`。在节点执行中途 `os._exit` 时，已完成的写入还在 `writes` 表，没有落成下一个 checkpoint。
- 修改：给真实 checkpoint 图显式传 `durability="sync"`，保证每个 superstep 在进入下一步之前提交。
- 证据：SQLite 中同一 thread_id 的 checkpoint 从 1 个 input 行增加到 9 个步骤；子进程恢复测试断言 `first` 节点只执行一次。

**3. 给没有 checkpointer 的测试图传 `durability` 会报 `_put_checkpoint_fut`。**

- 原因：LangGraph 在没有 checkpointer 时仍进入 sync 分支，内部对象缺少该属性。
- 修改：运行器先检查 `graph.checkpointer`，有才传 `durability="sync"`；没有则走普通 `invoke`。
- 证据：184 项全量测试恢复全绿，SSE 顺序测试不再出现 `error` 首事件。

**4. PowerShell 5.1 解析不了无 BOM 的中文脚本，MySQL 又拒绝带 BOM 的 `my.ini`。**

- 原因：Windows PowerShell 5.1 默认按 ANSI 读取无 BOM 文件；`Set-Content -Encoding UTF8` 会写 BOM，MySQL 配置解析器不认。
- 修改：脚本提示改为 ASCII；`my.ini` 用 ASCII 写入；`.env` 用 `UTF8Encoding(false)` 写无 BOM。
- 证据：`mysql_start.ps1` 可重复执行，`mysqld --version` 与 Alembic 迁移均成功。

**5. 本机 3306 已被另一个项目占用。**

- 原因：`D:\Codex\uav-emergency` 的 MySQL 8.0.46 正在监听 3306/33060。
- 修改：本项目固定 `127.0.0.1:3307`，数据目录独立，不注册服务。
- 证据：`/health` 返回 `database=ok`；MySQL 冒烟通过；重启服务后仍能按 trip id 读回 v2/v3。

**6. 网页弹窗的“关闭/取消”按钮点了没反应。**

- 原因：HTML 里有按钮，但全局点击代理只处理 `[data-action]`，这两个按钮缺少该属性。
- 修改：补 `data-action="cancel-dialog"`；真实浏览器点击验证弹窗关闭。
- 证据：截图 `09-v3-edit-dialog.png`；快捷指令、取消、原生必填提示均通过。

**7. 返回首页后“最近行程”还是旧缓存。**

- 原因：`handleRoute()` 回首页只重渲染，没有重新请求 `/trips`。
- 修改：回首页与行程读取失败时都调用 `loadRecent()`。
- 证据：重启后首页从 1 条旧内存记录刷新为 MySQL 中的 2 条真实记录。

### 真实验收记录

- **创建**：杭州三日，预算 2000 元；`planned`，总花费 1440 元，3 天，trace 完整。
- **MySQL**：`users=1, trips=1, messages=2, runs=1, plans=1`；重复保存同版本后 `plans` 仍为 1 行。
- **Checkpoint**：首次运行写入 9 个 checkpoint 步骤。
- **局部修改**：v1→v2，`changed_days=[1]`，第 1/3 天逐字段完全一致。
- **重启读回**：服务重启后仍返回 `planned / v2 / 第2天=西湖自然风光与茶歇`。
- **真实中断恢复**：整体重排运行中强制杀进程；重启后 `status=interrupted, resumable=true`；`/resume` 后完成 v3，trace 8 个节点无重复，说明已完成节点没有重跑。
- **真实澄清**：缺城市/日期时返回 `needs_clarification`；补“去杭州，2026年12月2日出发”后走 `merge_request` 并生成 3 天计划。
- **界面**：Swiper 5 页、版本 v3、每日修改弹窗、预算页降级警告均可见；截图保存在 `D:\Codex\travel-agent\screenshots`。

### 这一阶段学到什么

**“有 checkpointer”不等于“可恢复”。** 持久化策略必须和进程中断模型匹配；默认异步落盘在强杀进程时就是不可用的。`durability="sync"` 是这次闭环的关键开关。

**显式约束要用确定性代码兜底。** 小模型会漏掉“第 2 天”这种明确范围。把关键范围解析、patch 过滤、版本合并写成纯函数，比继续加提示词可靠。

**服务化要先可见，再持久化。** 阶段 A 用内存存储先把“输入→SSE→页面→按天修改”跑通，阶段 B 再替换 MySQL 和 Checkpoint，问题定位成本低很多。

**UI 验收必须点真按钮。** 只看代码会以为弹窗完整；真实点击才发现关闭/取消没有绑定，首页最近列表也不会刷新。

**本地基础设施要隔离。** 固定端口、独立数据目录、随机密码、`.env` 与被 gitignore 的密码文件，让项目不会污染其他项目和 C 盘。

## W4 · 登录鉴权、HTTPS 与云端模型（2026-12-01）

### 这一轮交付了什么

- 单用户登录：`scrypt` 密码哈希、签名会话 Cookie、登录失败限流、退出登录。
- 本地 HTTPS：自签证书、`Secure` Cookie、HSTS、CSP 与其余浏览器安全头。
- 云端模型：OpenAI 兼容客户端，支持 OpenAI / DeepSeek / Moonshot / 通义预设，也可接自定义兼容服务。
- 运维脚本：`setup_auth.ps1`、`generate_cert.py`、`configure_llm.ps1`、`check_llm.py`、`run_server.py`。
- 页面：独立登录页、首页“退出”、未登录自动跳转、模型说明从 `/health` 动态读取。

### 问题 → 原因 → 修改 → 证据

**1. 测试把真实 `.env` 的 HTTPS 设置带了进来。**

- 现象：登录测试拿到 `Secure` Cookie，但 TestClient 走 HTTP，后续请求不再携带 Cookie。
- 原因：`Settings()` 会读取真实 `.env`，测试只隔离了鉴权开关，没有隔离 TLS。
- 修改：`tests/conftest.py` 同时设置 `AUTH_ENABLED=false` 与 `HTTPS_ENABLED=false`；需要 HTTPS 的测试显式覆盖。
- 证据：`test_login_logout_roundtrip_with_json` 恢复通过。

**2. 登录成功但配置写错时，只有登录时才暴露。**

- 现象：密码哈希格式错误时，应用能启动，但任何密码都无法登录。
- 原因：启动时只检查“非空”，没有检查哈希结构。
- 修改：`is_valid_password_hash()` 校验算法、参数、盐和摘要长度；`create_app` 配置无效时 fail closed。
- 证据：`test_malformed_password_hash_is_rejected`。

**3. 云端 Key 缺失会让应用无法启动。**

- 现象：切到云端 provider 但未填 Key 时，启动阶段直接抛错，页面也打不开。
- 原因：模型工厂把配置错误当成了不可恢复的启动错误。
- 修改：启动时降级为 `UnavailableLLMClient`，`/health` 返回 `degraded` 和具体原因；真正生成时才给出可读错误。
- 证据：`test_health_reports_missing_cloud_key_without_crashing`。

**4. 首页模型说明写死 Ollama。**

- 现象：切换到云端后，首页仍显示“模型为 Ollama qwen3:8b”。
- 原因：文案是静态 HTML。
- 修改：`/health` 增加 `llm_label`，前端拉取后用 `textContent` 更新。
- 证据：截图 `D:\Codex\travel-agent\screenshots\13-home-w4.png` 显示 `模型 ollama · qwen3:8b`，切换 provider 后会同步变化。

### 真实验收记录

服务：`uv run python scripts/run_server.py`，HTTPS `https://127.0.0.1:8443`。

```text
GET /            匿名 -> 303 /login?next=/
GET /trips       匿名 -> 401 UNAUTHORIZED
POST /auth/login 错误密码 -> 401
POST /auth/login 正确密码 -> 200，Set-Cookie: HttpOnly; Secure; SameSite=Lax
GET /trips       已登录 -> 200（读回 W3 的两条杭州行程）
POST /auth/logout -> 204，再次 GET /trips -> 401
GET /health -> {"status":"ok","database":"ok","checkpoint":"ok","auth":"ok","tls":"enabled","llm":"ok"}
```

登录页与登录后首页截图：

- `D:\Codex\travel-agent\screenshots\11-login.png`
- `D:\Codex\travel-agent\screenshots\12-home-auth.png`
- `D:\Codex\travel-agent\screenshots\13-home-w4.png`

### 这一阶段学到什么

**安全配置要 fail closed。** 鉴权开关打开但凭据缺失或格式错误时，宁可启动失败，也不要悄悄退化成无保护模式。

**测试必须隔离真实环境。** 只要 `Settings()` 还读 `.env`，测试就会受本机配置影响；显式覆盖关键开关比“在我机器上是绿的”可靠。

**HTTPS 不只是换个端口。** `Secure` Cookie、HSTS、CSP、未登录跳转和 SSE 订阅要一起验证，才能算闭环。

**云端模型要区分“配置错误”和“运行错误”。** 配置问题应在启动或健康检查阶段可见，运行错误则进入行程的 degraded/failed 状态，不能把页面拖垮。

**自签证书是本地方案，不是公网方案。** 浏览器会警告；公网部署需要 CA 证书、域名和反向代理，这部分留给后续。

## W5-V1 · 端到端评估（2026-12-02）

### 这一轮交付了什么

- 26 个固定场景，覆盖需求理解、计划质量、多轮对话与故障恢复。
- 437 条确定性断言，检查业务结果、结构完整性、预算算术、证据补全、重试反馈、
  局部重排逐字段不变性、失败时旧版本保留。
- `scripts/evaluate.py` 一条命令跑完，输出 Markdown 与 JSON 报告到
  `D:\Codex\travel-agent\evaluations`。
- `tests/e2e/test_evaluation.py` 把场景集接入 pytest；新增 HTTP 回归测试。
- `docs/evaluation.md` 记录方法、场景清单、结果、开源方案对照与边界。

### 问题 → 原因 → 修改 → 证据

**1. 追问天气后，行程状态从 `planned` 退回 `ready`。**

- 现象：计划仍在、版本仍为 1，但列表状态变成“已就绪”，看起来像还没生成。
- 原因：`TripRunner` 开跑前先把 `trip.status` 写成 `running`，完成时又把这个值
  当作“上一状态”；`answered` 只能保留一个已经被覆盖的 `planned`。
- 修改：改为 `running` 之前捕获 `previous_trip_status` 并传入完成阶段；
  `answered / new_trip_suggested / ready` 统一保留已有的 `planned / degraded`。
- 证据：评估场景 `C07/C08/C09` 从失败转为通过；
  `test_question_keeps_planned_status_and_plan_version` 通过；全量 215 项测试通过。

**2. 场景脚本多给一个响应，评估会悄悄通过。**

- 现象：如果路由没有走到预期节点，未消费的脚本不会报错，场景可能“假绿”。
- 原因：只检查了最终结果，没有检查输入脚本是否被完整消费。
- 修改：每轮开始和结束都检查 `ScriptedLLM.pending()`，多给或少给都立即失败。
- 证据：所有场景执行后 `pending_responses` 为空。

**3. “评估”容易滑向只测函数，不测真实链路。**

- 现象：直接调用 Graph 节点很快，但会绕过状态装载、消息持久化、运行状态与结果汇总。
- 原因：函数级测试无法发现 `running → planned` 这种服务层状态错误。
- 修改：评估统一走 `TripService + TripRunner + InMemoryTripStore + LangGraph`，
  只在模型与外部工具处使用替身。
- 证据：本轮状态 bug 正是在 runner 层被发现，而不是节点测试里。

### 真实验收记录

```text
场景 26 个，通过 26，失败 0，通过率 100.0%，耗时 1191 ms
需求理解 6/6；计划质量 7/7；多轮对话 9/9；故障恢复 4/4
全量 pytest：215 项收集，214 通过，1 跳过
```

报告：
`D:\Codex\travel-agent\evaluations\20261202-185118-w5-v1-final\report.md`

### 这一阶段学到什么

**评估的价值是发现“测试之外的状态”。** 单测证明节点函数正确，端到端评估才能发现
“计划没变，但业务状态被覆盖”这种用户可见的错误。

**确定性场景比“多跑几次真实模型”更适合做回归门禁。** 先把编排、预算、局部性和失败
收敛固化成 437 条断言，再把真实模型质量作为单独一层评估，问题才能分开定位。

**脚本化模型也要防止“假绿”。** 不仅要断言结果，还要断言脚本被消费；否则路由走错时，
多出来的响应会安静地留在队列里。

**开源方案要先比较再决定用不用。** DeepEval、Promptfoo、Ragas 都成熟，但当前要测的是
确定性业务规则，不是 LLM judge 分数。先保留轻量 harness，等真实模型质量对比时再引入，
比一开始堆框架更符合“快速闭环”。

## W5-V2 · Docker Compose（2026-12-02）

### 目标与结果

把“本机 Python + 便携 MySQL”换成一条命令可复现的容器环境：

```text
浏览器 → 127.0.0.1:8010 → app 容器 → mysql 容器（仅内网）
                              └─ /data 持久卷
```

验收结果：

```text
app healthy、mysql healthy
/health：status=ok, database=ok, checkpoint=ok, auth=ok, llm=ok
MySQL 表：messages / plans / runs / trips / users
登录接口 200，登录页与首页 200
restart app 后密码不变、健康检查仍为 ok
```

### 遇到的问题与修复

**1. 容器继承了宿主机回环代理。**

- 现象：`pip install` 在构建阶段失败，日志显示访问 `127.0.0.1:7897`。
- 原因：宿主机的 `HTTP_PROXY` / `HTTPS_PROXY` 被 Docker 构建继承；
  容器内的 `127.0.0.1` 是容器自身，不是宿主机。
- 修复：Compose build args 默认传空代理并设置 `NO_PROXY=*`；
  需要代理时显式传入容器可达地址，而不是直接复用回环地址。

**2. 健康检查不该依赖额外安装。**

- 初版在镜像里安装 `curl` 做健康检查，增加构建失败面。
- 改为 Python 标准库 `urllib.request`，基础镜像已有 Python，少一次网络依赖。

**3. 自动生成的凭据必须持久化。**

- 密码和会话密钥写入 `app-data:/data`，而不是每次启动重新生成。
- 否则每次 `restart` 都会让已有会话失效，也无法稳定登录。

### 这一阶段学到什么

**“能跑”与“别人能复现”是两件事。** 本机脚本依赖路径、端口和已安装运行时；
容器把依赖、初始化 SQL 和启动顺序一起固化，才形成可交付的闭环。

**构建期网络和运行期网络要分开看。** 代理在宿主机可用，不代表容器内可用；
回环地址在容器里含义完全不同。排查时要先确认“这段代码在哪个网络命名空间执行”。

**健康检查要尽量少依赖。** 用镜像已有运行时完成探活，比为了一个 HTTP 请求再装工具更稳。

**持久化要覆盖“隐式状态”。** 不只是 MySQL 数据，Checkpoint、会话密钥、自动密码都属于状态；
漏掉任何一个，重启后行为就会变化。

## W5-V3 · 文档与证据映射（2026-12-02）

### 做了什么

新增 `docs/architecture.md` 与 `docs/evidence-map.md`：

- 架构文档只描述已实现能力，明确非目标与失败语义；
- 证据表把 README 中的技术声明映射到实现文件与测试；
- 没有自动化证据的项（浏览器界面、Compose 手工验收）明确标注，不用“测试通过”含糊带过。

### 这一阶段学到什么

**“写进简历”之前先做证据审计。** 一条技术声明如果不能指向代码和测试，就很容易从
“我用了 LangGraph”滑成“我会 Agent 编排”。证据表强迫自己区分实现、测试和手工验收。

**诚实标注缺口比补齐漂亮话更有价值。** 前端没有浏览器自动化测试、Compose 没有容器
自动化测试，这些缺口写出来，后续才知道该补哪里；藏起来只会让演示风险变大。

**架构文档要写边界和失败路径。** 只画正常流程的架构图没有决策价值；状态归属、
降级语义、哪些东西不重试，才是维护时真正要看的部分。

## UI-1 · 湖蓝绿视觉重构（2026-12-02）

### 做了什么

- 把米色纸张风换成湖水蓝、树叶绿和雾白；
- 用用户提供的湖景与林间照片做主视觉，不再只靠文字和细线；
- 首页改为“左文案 + 右湖景 + 叠放输入卡”；
- 行程封面改为整幅照片，预算页改为深湖渐变回执卡；
- 每日页加入照片横幅、玻璃景点卡和青绿日期栏；
- 登录页改为全屏湖景 + 半透明登录卡；
- 用 `430 × 932` 手机视口实际检查首页、预算页和每日页。

### 这一阶段学到什么

**照片不能只当背景，要参与构图。** 首页如果只是把照片铺在右边、表单另起一块，
仍然像两个模块拼在一起；让输入卡压住照片下沿，画面才形成一个整体。

**颜色要落到变量，而不是逐处替换。** 先把湖蓝、青绿、雾白、暖沙定义成 token，
再改组件；否则下一次换主题会在几十个十六进制值里迷路。

**静态资源必须处理缓存。** 只改 CSS 文件，浏览器仍可能用旧缓存；给
`styles.css` 和 `app.js` 加版本参数后，实际截图才反映新样式。

**移动端不能靠“应该会自适应”判断。** 把视口切到真实手机尺寸截图，才发现
三列数据卡和照片说明需要单独压缩。

## W6-V1 · PWA 与生产反向代理（2026-12-02）

### 做了什么

- 新增 `manifest.webmanifest`、根路径 `sw.js` 和离线页：
  静态资源 cache-first，导航 network-first，`/trips` 等 API 不进入缓存；
- 从湖景照片生成 192/512/maskable/Apple Touch 图标；
- 新增生产 Compose：Caddy 监听 80/443，应用只在内部网络暴露 8010，
  MySQL 不映射端口；
- Caddy 对 `/trips/*/events` 关闭响应缓冲，保证 SSE 不被代理聚合；
- 新增 `setup_prod_env.ps1`，一次生成域名、MySQL 随机密码、密码哈希和会话密钥；
- 新增 `SESSION_COOKIE_SECURE`，让 TLS 在 Caddy 终止时仍能签发 Secure Cookie。

### 问题 → 原因 → 修改 → 证据

**1. Compose 把 scrypt 哈希里的 `$` 当成变量。**

- 现象：本机登录正常，容器里永远 401；`docker compose config` 显示哈希被截断。
- 原因：Compose 会对 `.env` 与 `env_file` 的值做变量插值，
  `scrypt$16384$8$1$salt$hash` 被拆成多个“变量”。
- 修改：拆成 `.env.prod`（参与插值）与 `.env.app`（应用密钥），
  生成脚本把哈希里的 `$` 转义为 `$$`。
- 证据：`docker compose config` 无变量告警；用生成的密码登录返回 200，
  `Set-Cookie` 同时包含 `secure / httponly / samesite=lax`。

**2. 反向代理后会话 Cookie 不再是 Secure。**

- 现象：应用自身 `HTTPS_ENABLED=false`（TLS 由 Caddy 终止），
  SessionMiddleware 因此不会加 `Secure`。
- 原因：把“是否由本机 uvicorn 直接提供 HTTPS”和“浏览器到入口是否 HTTPS”混成了一个开关。
- 修改：新增 `SESSION_COOKIE_SECURE`，默认沿用 `HTTPS_ENABLED`；
  生产 Compose 显式设为 `true`。
- 证据：`tests/integration/test_pwa.py::test_secure_cookie_can_be_enabled_behind_tls_proxy`
  通过；Caddy 入口实测 `Set-Cookie` 含 `secure`。

**3. Service Worker 很容易把登录态写进缓存。**

- 现象：如果对所有 GET 做 cache-first，已登录首页会被缓存，
  退出或换账号后仍可能看到旧页面。
- 原因：把“盒子”与“私人行程”当成同一类资源。
- 修改：只缓存 `/static/` 下的公开静态资源；导航请求走网络，
  断网时只回退到无数据的离线页；API 不进入缓存分支。
- 证据：`test_manifest_and_service_worker_are_public` 校验 Worker 内容与
  `Service-Worker-Allowed: /`；Caddy 入口实测离线页 200。

### 真实验收记录

```text
生产栈（Caddy 内部 CA，本机 18443）：
/health：status=ok, database=ok, checkpoint=ok, auth=ok, llm=ok
HSTS：max-age=31536000; includeSubDomains
/manifest.webmanifest：200，application/manifest+json
/sw.js：200，Service-Worker-Allowed: /
登录：200，Secure + HttpOnly + SameSite=Lax
登录后首页：200；离线页：200；HTTP 入口：308 跳转 HTTPS
浏览器：SW scope=/、activated、controller=/sw.js
断网：静态资源 200；未缓存 API 失败；顶层导航回退离线页

全量 pytest：219 项收集，218 通过，1 跳过
compileall：通过
```

### 这一阶段学到什么

**“配置能启动”不等于“配置能登录”。** 哈希在 Compose 里的 `$` 插值没有任何报错，
只会让登录稳定失败；把密钥文件按“是否参与插值”拆开，比事后猜转义规则可靠。

**TLS 终止位置改变的是信任边界，不只是端口。** 应用不再直接处理证书，
但必须显式知道“浏览器到入口是 HTTPS”，否则 Secure、HSTS 这些属性会悄悄失效。

**离线能力要先划清缓存边界。** PWA 不是“把所有东西都缓存”；公开静态资源可以，
带登录态的 HTML 和行程 API 不行。先定义什么绝不缓存，再写 cache-first。

**本机验收要模拟生产拓扑，而不是只换端口。** 用独立 Compose 项目、内部 CA、
非 80/443 端口跑通，才能提前发现“代理后 Cookie 不 Secure”“SSE 被缓冲”这类问题。

**测试方法也会骗人。** 一开始用 iframe 验证离线回退，页面始终不加载；
实际是响应头 `frame-ancestors 'none'` 禁止被嵌入，而不是 Service Worker 失效。
改成顶层导航后才复现真实用户路径。排查“功能坏了”之前，先确认测试场景是否被安全策略改变。
