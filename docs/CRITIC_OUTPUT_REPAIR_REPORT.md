# WorkflowCriticAgent 结构化输出失败诊断与修复报告

完成日期：2026-12-18（Asia/Shanghai）

## 结论

当前代码已对 WorkflowCriticAgent 的结构化结果增加更明确的字段合同、严格布尔校验、脱敏错误路径记录，并增加最多一次、只针对 Critic schema 校验错误的纠正请求。重试仍受当前 Loop 剩余时间、30 秒单次 Provider timeout 和现有重试上限约束。

修复后的真实 DeepSeek 长沙两日规划成功：Critic 第一次响应即通过 Schema，无需重试；审查通过后生成了待用户确认 candidate。真实 AMap POI 和 Walking Route 均成功，所有 Provider 记录 `is_mock=false`。本次完整请求约 31.1 秒。

旧失败路径中没有保留完整原始 HTTP response body。现存 traceback 的 Pydantic ValidationError 显示解析后的输入对象含 `description`、`findings`、`checked_tool_invocations`，缺少必需的 `accepted` 字段。无法从旧记录确定模型完整原始文本、为什么模型生成了 `description` 或中转站是否转换了响应，因此报告不把推测写成根因。

## 真实根因和证据

### 字段缺失发生在模型响应解析阶段

当前 `OpenAIProvider.generate_structured()` 将 Pydantic response model 直接作为 `response_format` 传给 `chat.completions.parse()`。`WorkflowReview.accepted` 是必需字段，没有默认值。旧失败 traceback 显示 OpenAI SDK 在 `parse_chat_completion → model_validate_json` 阶段抛出 Pydantic ValidationError，错误位置为 `accepted` missing。

所以字段没有在应用的字段映射或 Orchestrator 中丢失。SDK 没有产出合法的 parsed `WorkflowReview` 对象。

### 当前 Schema 确实传给 Provider

Adapter 调用为：

```python
client.chat.completions.parse(
    model=self.model,
    messages=...,
    response_format=response_model,
)
```

成功响应后 Adapter 再调用 `response_model.model_validate(parsed)`。DeepSeek 此前和本轮真实请求均成功解析过 `WorkflowReview`，说明它能在某些请求中支持该接口和 schema，但历史失败说明这不保证每次生成的对象完整。

### 错误分类与可观测性缺口

Adapter 原先把所有 Pydantic ValidationError 转成 `invalid_provider_response`，没有把安全的错误字段路径写入结构化日志。异常 cause 内部保留 ValidationError，但 API 不暴露详细内容。Orchestrator 用泛化 `critic_failed` 事件处理 ProviderError，降低了 invocation 记录的可追踪性。

完整原始响应体没有在本项目日志中记录。这避免了意外记录模型输入和敏感内容，但也意味着旧响应不能事后完整复查。修复采用字段路径和错误类型日志，不记录原始响应、用户上下文、Key 或请求头。

此前成功而本次失败与 Structured Output 有条件兼容并不矛盾。此前样本只证明成功请求可解析，不能证明每次复杂 Critic 输出都会满足 required fields。当前已有证据不足以区分模型偶发遗漏和上游兼容层行为变化。

## Schema 修改

| 字段 | 修改前 | 修改后 |
| --- | --- | --- |
| `accepted` | 普通必需 `bool`，无描述 | 必需 `StrictBool`，Schema 描述强调字段必须出现，且仅在当前阶段证据满足时为 true |
| `findings` | 默认空字符串数组，无最大项数 | 默认空数组，最多 8 项，明确为简洁、证据型 findings |
| `checked_tool_invocations` | 默认字符串数组，无最大项数 | 默认数组，最多 64 项，与 Orchestrator 审核边界一致 |
| extra fields | Pydantic 默认处理 | `extra="forbid"`，避免模型返回未定义字段并被静默忽略 |

没有给 `accepted` 添加默认值。缺失字段不会被补为 true；非布尔值也会失败验证。

## 修复策略

### 有限 Critic structured-output retry

当且仅当以下条件同时成立时重试一次：

- `request.agent_name == "workflow_critic_agent"`。
- response model 是 `WorkflowReview`。
- Provider 层 Pydantic ValidationError。
- 当前调用预算尚有一次 retry。

第二次请求在 system instruction 中加入纠正要求，包括必需字段和安全的错误路径/类型列表，不附加原始模型输出，不推断 `accepted` 值。纠正请求仍使用相同 Pydantic schema。

重试次数来自现有 `llm_max_retries`，并受剩余 Loop deadline 推导出的 `call_max_retries` 限制。没有延长 Loop 或单次 timeout。无效认证、请求参数错误、一般 Super Agent/Discovery Schema 错误不会获得这项 Critic 专用重试。

重试后仍失败时返回 `invalid_provider_response`，日志记录 Agent、模型、validation field path、尝试次数、剩余 Loop 时间和错误类别。Orchestrator 记录失败 invocation 和失败 Critic event，findings 明确说明候选不能被批准。没有任何路径将失败视为接受。

## 修改文件

| 文件 | 修改 |
| --- | --- |
| `city_quest/agents/schemas.py` | WorkflowReview 严格 required bool、字段描述、集合上限和 extra forbid |
| `city_quest/agents/implementations.py` | 明确 Critic role 必须返回 accepted、findings、checked_tool_invocations |
| `city_quest/agents/orchestrator.py` | Critic Prompt 明确完整对象要求；ProviderError 以具体错误码和尝试数记录，失败时不能批准 |
| `city_quest/providers/llm/openai_adapter.py` | Critic Schema 校验失败时的单次纠正重试、安全 validation path 诊断 |
| `tests/unit/test_llm_provider.py` | 覆盖缺失字段纠正重试、非法 accepted 类型、重试耗尽失败 |
| `tests/unit/test_agent_workflow.py` | 验证 Critic Provider 失败时 finish 不会成功 |
| `tests/integration/test_ai_trip_planning.py` | 验证 Critic 结构化失败时没有候选行程 |
| `docs/CRITIC_OUTPUT_REPAIR_REPORT.md` | 本报告 |

没有数据库 Schema 或 Migration 变化。

## 自动化验证

- 聚焦测试：27 passed。
- 全量 pytest：173 passed，180.86 秒。
- TypeScript：`npm run check` 通过。
- 前端生产构建：`npm run build` 通过。
- Python compileall：通过。
- Alembic：`No new upgrade operations detected.`

自动化测试确认：成功响应按实际 boolean 语义解析；缺失 `accepted` 最多纠正重试一次；`"yes"`、`1` 和 `null` 不被当作 boolean；耗尽重试后返回 `invalid_provider_response`；Critic 失败不会生成 candidate；正常拒绝仍保持拒绝语义。

## 真实 DeepSeek 完整规划重测

使用当前 `deepseek-v4-flash`，真实 AMap Places/Walking Provider 和 Alembic 初始化的临时 SQLite。正式数据库和正式 `.env` 未修改。输入为长沙两日、自然风光/历史文化、moderate、walking、必去岳麓山。

结果：

- Super Agent 真实结构化调用成功。
- Discovery Agent 真实调用成功，真实 AMap POI 搜索 2 次，全部 `is_mock=false`。
- Route Agent 生成合法两日计划，成功调用真实 AMap Walking Tool 2 次，均 HTTP 200、`is_mock=false`。
- Super Agent 决定进入 finish 审核。
- WorkflowCriticAgent 真实请求耗时约 8.828 秒，输入 4,624 Token、输出 1,897 Token，`is_mock=false`，第一次响应就通过 `WorkflowReview` Schema，`accepted` 存在，值为 true。没有触发 retry。
- Critic 结果被 Orchestrator 记录为 `accepted`，Loop 以 `success` 结束。
- API 请求约 31.1 秒。
- 生成 candidate，日期覆盖 2027-05-01 和 2027-05-02，状态为 `candidate`，等待用户确认。
- 没有自动接受 candidate。

这是本轮 DeepSeek 真实 Provider 验收，不是 Mock 测试。Critic retry 的实际恢复分支由自动化测试验证，本次真实请求未触发该分支。

## 未解决问题

- 旧失败调用的完整原始 response body 不可用，因此不能证明缺字段由 DeepSeek 模型本身还是 OpenAI-compatible 中转响应改写导致。
- 本次一次成功不能证明 Critic Schema 输出长期稳定；有限 retry 后失败仍会安全阻止候选。
- 当前 Critic Schema 结构化输出仍依赖中转站正确支持 Pydantic JSON Schema。
- 没有修改 DeepSeek 配置、Agent 架构、90 秒 Loop deadline、单次 timeout、预算、AI 景点解释、前端或旧项目。
