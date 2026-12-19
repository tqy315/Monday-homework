# Super Agent OpenAI `invalid_request` 故障诊断报告

## 结论

这次首轮失败不是预算字段移除造成的 `SuperAgentDecision` Schema 不兼容。当前真实配置为模型 `gpt-6.2-sol`，OpenAI-compatible Base URL 主机为 `blankapi.com`，请求使用 `POST /v1/chat/completions` 的 `chat.completions.parse`，并把 Pydantic `SuperAgentDecision` 作为 `response_format`。

故障证据显示中转服务返回 HTTP 400，异常类型为 SDK `BadRequestError`，上游 JSON 类型为 `invalid_request_error`。上游没有提供具体 `code` 或 `param`，消息为脱敏后的“上游服务暂时不可用，请稍后重试”。这说明中转站用 400 包装了临时上游故障。此前 Adapter 把所有 `BadRequestError` 都映射为不可重试的 `invalid_request`，因此 Loop 直接以 `provider_error` 结束，Discovery 没有启动。

同一真实模型和相同 `SuperAgentDecision` Schema 的独立请求随后成功，说明模型和 Pydantic 结构化输出路径是可用的。没有重新引入预算字段、没有更换模型或 API Key、没有延长 Loop timeout。

## 请求链路和实际证据

调用路径为 `POST /api/v1/itineraries/ai-plan` → `AgentRuntime.build_trip_planning_workflow()` → `AITripPlanningWorkflow.run()` → `SuperAgentOrchestrator.run()` → `ToolCallingAgent.decide_next()` → `BaseAgent.run()` → `OpenAIProvider.generate_structured()` → `client.chat.completions.parse()`。

实际配置和请求特征如下。

- Provider：`openai`
- Model：`gpt-6.2-sol`
- Base URL：`https://blankapi.com/v1`
- Endpoint：`https://blankapi.com/v1/chat/completions`
- SDK 方法：`chat.completions.parse`
- Response format：Pydantic `SuperAgentDecision`
- 决策字段：`action`、`rationale`、`tool_name`、`agent_name`、`arguments`、`final_result`、`failure_reason`、`revision_intent`
- 首轮允许动作：`call_agent`、`call_tool`、`finish`、`fail`

故障发生在 HTTP 请求响应阶段，不是请求构造前的 Pydantic 输入校验，也不是返回结果解析。SDK 抛出 `BadRequestError`，Adapter 原先在 `except BadRequestError` 中丢弃了上游 body，只保留 `invalid_request`。

对同一 `SuperAgentDecision` Schema 的三次真实最小请求观察到一次中转站 HTTP 400 和两次成功。一次完整首轮探针也成功返回 OpenAI invocation，随后模型主动选择了 `fail` 动作。另一次首轮探针在中转站 400 后执行有界重试，第二次请求超过单次 Provider timeout，按现有超时边界结束。该结果与临时中转服务故障一致，不能证明 Schema 不兼容。

## 修复内容

### Adapter 错误分类

`city_quest/providers/llm/openai_adapter.py` 现在在 HTTP 400 时记录安全的上游诊断字段，包括 HTTP 状态、上游错误类型/代码/参数、脱敏消息、模型、endpoint、response format 模式、响应 Schema 名称、请求阶段、重试次数和请求大小统计。不会记录 API Key、Authorization Header、完整 Prompt 或敏感请求头。

当上游 400 消息明确包含 `temporarily unavailable`、`暂时不可用` 或 `稍后重试` 时，Adapter 将其分类为 `provider_unavailable`、HTTP 503、可重试，并仍受现有 `CITYQUEST_LLM_MAX_RETRIES` 限制。普通结构化请求错误仍保持 `invalid_request` 和不可重试语义。

### 日志可观测性

JSON 日志增加 Agent 名称、请求阶段、模型、异常类型、脱敏错误摘要、Loop iteration、重试次数、retryable、endpoint 和结构化响应字段。Agent/Loop 仍只向外部 Trace 返回安全错误码和摘要。

### 测试

新增 Adapter 测试验证 HTTP 400 诊断字段、密钥脱敏和临时上游故障的有界重试。现有 Loop 测试继续验证 Agent Loop、最大迭代和 Provider 错误处理。

## 验证结果

- Super Agent/LLM/Loop 定向测试：24 passed。
- 全量 pytest：157 passed，0 failed，126.00 秒。
- Python `compileall`：通过。
- TypeScript 检查：通过。
- 前端生产构建：通过。
- `alembic check`：通过，`No new upgrade operations detected.`
- 真实最小 `SuperAgentDecision` 请求：同一模型和 Schema 观察到成功调用，证明结构化响应通道可用。
- 真实首轮 Loop 探针：一次成功生成 OpenAI Super Agent invocation。另一次遇到中转站临时 400 后按有界重试进入现有 timeout 边界。

本轮没有继续运行完整多日规划。此前 Discovery 和真实 POI Tool 已验证成功，完整规划后续还受高德步行路线账户配额和既有 90 秒 Loop 时限影响。该问题未在本轮扩大处理范围。

## 未解决事项

中转站仍可能间歇性返回 HTTP 400 并附带泛化的临时不可用消息。当前修复只对该明确消息做一次现有上限内的重试，没有调整模型、Key、Provider 或 Loop timeout。若中转站返回真正的 Schema/参数不支持错误，将继续报告为不可重试 `invalid_request`，便于后续根据具体上游证据处理。
