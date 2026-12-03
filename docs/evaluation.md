# 端到端评估（W5-V1）

记录日期：2026-12-02。

## 目的

W1–W4 已经证明单点能力可用，但“单测全绿”不能回答三个问题：

1. 同一份输入经过真实服务链路后，结果是否仍然结构完整、预算自洽？
2. 局部修改是否真的只动指定天，而不是悄悄重排整份计划？
3. 失败时能否保留旧版本、说清原因，而不是留下半成品？

本评估用固定场景集把这些问题变成可重复的断言，不依赖网络、数据库或真实模型。

## 执行方式

```powershell
uv run python scripts/evaluate.py --label w5-v1
```

报告默认写入：

```text
D:\Codex\travel-agent\evaluations\<时间戳>-<标签>\report.md
D:\Codex\travel-agent\evaluations\<时间戳>-<标签>\report.json
```

每次执行使用新的 `InMemoryTripStore` 与 `TripRunner`，不读写 MySQL、不调用 Ollama 或云端模型。

## 为什么结果可重复

- 模型使用 `ScriptedLLM`：按 Pydantic Schema 标题分派响应，可同时模拟非法结构、超预算、连接失败和重试反馈。
- 天气与景点使用确定性 Provider；降级场景分别模拟“工具失败”和“证据不匹配”。
- 输入日期固定为 `2026-12-02`，不依赖执行当天。
- 场景执行后检查脚本化响应是否全部被消费；多给或少给响应都会立即失败。

这衡量的是系统编排与业务规则，不是真实模型的语言理解质量。真实模型仍需通过
`scripts/check_llm.py` 和人工端到端抽样验证。

## 开源方案对照

先查了成熟方案，再决定是否引入：

- [DeepEval](https://github.com/confident-ai/deepeval)：pytest 风格，强调 LLM-as-judge
  与 50+ 指标，适合真实模型输出质量评估；但本阶段要断言的是状态迁移、预算算术和
  “未受影响天逐字段不变”，这些确定性规则不需要 judge，引入框架反而增加依赖。
- [Promptfoo](https://github.com/promptfoo/promptfoo)：YAML 场景、多模型横向对比和红队测试很强，
  适合 prompt 迭代；对本项目的多轮状态机与旧版本保留不够直接。
- [Ragas](https://github.com/explodinggradients/ragas)：RAG 检索指标为主，当前项目没有 RAG
  知识库，不匹配。

结论：本轮保留轻量自研 harness，复用现有 `TripService + TripRunner + pytest`，
不新增运行依赖、不产生模型调用费用。等进入“真实模型质量对比”时，再评估用 DeepEval
或 Promptfoo 做补充，而不是替换确定性业务断言。

## 覆盖维度

| 维度 | 场景数 | 主要验证 |
| --- | ---: | --- |
| 需求理解 | 6 | 完整输入、缺失日期、模糊输入、提取重试、持久失败、相对日期贯穿 |
| 计划质量 | 7 | 结构与预算、天气降级、景点降级、结构重试、超预算重试、持久失败、校验反馈 |
| 多轮对话 | 9 | 澄清合并、单日局部性、补丁合并、整单重排、只改预算、预算不足、追问、新建拦截、范围未知 |
| 故障恢复 | 4 | 模型断连、局部重排失败保留旧版、证据不匹配、重复景点警告 |

## 场景清单

| 场景 | 维度 | 证明什么 |
| --- | --- | --- |
| `A01-complete-fixed-date` | 需求理解 | 三日计划结构、预算、证据补全与 trace 完整 |
| `A02-missing-start-date` | 需求理解 | 只追问缺失日期，不进入工具与生成 |
| `A03-vague-request` | 需求理解 | 一次列出四个核心缺失字段 |
| `A04-extract-retry` | 需求理解 | 首次天数越界，第二次修正后继续 |
| `A05-extract-persistent-failure` | 需求理解 | 连续非法输入失败，原因可定位到 `days` |
| `A06-relative-date` | 需求理解 | 解析后的相对日期贯穿到计划首日 |
| `B01-five-day-chengdu` | 计划质量 | 五日、单景点、跨城市证据与预算仍成立 |
| `B02-weather-degraded` | 计划质量 | 天气失败仍出行程，警告可见 |
| `B03-poi-degraded` | 计划质量 | 景点失败不伪造坐标，计划降级 |
| `B04-schema-retry` | 计划质量 | 非法结构触发一次重试后成功 |
| `B05-over-budget-retry` | 计划质量 | 超预算反馈进入下一次生成，重试后落入预算 |
| `B06-plan-persistent-failure` | 计划质量 | 连续非法不产出半成品 |
| `B07-city-feedback-retry` | 计划质量 | 第二次提示词包含 `E_CITY_MISMATCH` 反馈 |
| `C01-clarify-then-plan` | 多轮对话 | 澄清轮携带已有草稿，而不是重新猜 |
| `C02-modify-second-day` | 多轮对话 | 模型误判整单时，“第 2 天”仍收敛为单日 |
| `C03-modify-day-with-patch` | 多轮对话 | 单日重排同时写回节奏补丁 |
| `C04-full-style-replan` | 多轮对话 | 整单重排重新查询工具并更新全部天 |
| `C05-budget-only-replan` | 多轮对话 | 只改预算复用骨架，不调用生成 |
| `C06-budget-decrease-degraded` | 多轮对话 | 预算低于成本时保留行程并明确超支 |
| `C07-question-only` | 多轮对话 | 追问不改变计划、版本与业务状态 |
| `C08-new-trip-no-overwrite` | 多轮对话 | 新目的地只引导新建，不覆盖旧计划 |
| `C09-unknown-scope` | 多轮对话 | 范围未知时追问，旧行程保持不变 |
| `D01-transport-error` | 故障恢复 | 连接失败一次收敛，不做无意义重试 |
| `D02-replan-failure-keeps-old` | 故障恢复 | 单日重排连续失败后保留完整旧版本 |
| `D03-poi-evidence-mismatch` | 故障恢复 | 有证据但不匹配时降级，不写假坐标 |
| `D04-duplicate-attraction` | 故障恢复 | 重复景点是警告，不阻断计划 |

## 本轮结果

| 指标 | 结果 |
| --- | ---: |
| 场景数 | 26 |
| 通过 | 26 |
| 失败 | 0 |
| 通过率 | 100.0% |
| 断言数 | 437 |
| 总耗时 | 1191 ms |

分类结果：

| 维度 | 通过/总数 |
| --- | ---: |
| 需求理解 | 6/6 |
| 计划质量 | 7/7 |
| 多轮对话 | 9/9 |
| 故障恢复 | 4/4 |

详细报告：`D:\Codex\travel-agent\evaluations\20261202-185118-w5-v1-final\report.md`。

## 评估发现并修复的问题

**追问后行程状态从 `planned` 退回 `ready`。**

- 现象：C07 追问天气后，计划仍在、版本未变，但行程列表状态变成 `ready`。
- 原因：`TripRunner` 开跑前把 `trip.status` 改为 `running`，完成时又把这个值当作“上一状态”；
  `answered / new_trip_suggested` 只能保留一个已经丢失的 `planned`。
- 修改：在改为 `running` 之前捕获真实 `previous_trip_status` 并传入完成阶段；
  同时让 `ready` 结果也保留已有的 `planned / degraded`。
- 证据：`C07`、`C08`、`C09` 通过；新增 HTTP 回归测试
  `test_question_keeps_planned_status_and_plan_version`。

这说明评估不是“给已有测试再加一层”，而是能发现单测没有覆盖的状态迁移问题。

## 失败如何归因

每条断言都有名称和“预期 vs 实际”。执行异常单独记录为 `场景执行成功 = false`。
报告会把失败聚合为两类：

- **业务断言失败**：例如“第 2 天逐字段未变化”失败，说明局部重排越界。
- **执行异常**：例如脚本化响应未被消费，说明路由与场景脚本不一致。

## 已知边界

- 不覆盖 SSE 时序、MySQL 持久化、HTTPS 与登录；这些由既有集成测试和 W3/W4 验收负责。
- 不评价真实模型的提取准确率；脚本化模型只提供固定输入。
- 断言数量会随计划天数增长，报告中的总断言数只用于同版本比较，不作为质量分数。
- 当前是单机、单用户场景；多用户隔离与公网部署尚未进入本阶段。

## 下一步

按 W5 路线继续：

1. **V3 文档与简历映射**：每条技术声明都指向代码、测试或评估证据。
2. 视需要增加“真实模型抽样评估”开关，但保持默认离线、可重复。
3. 公网入口骨架（Caddy + 自动证书）已补齐；真正上线前还需域名、云主机与多用户隔离。
