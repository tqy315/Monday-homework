# LLM 模型替代方案只读评估报告

评估日期：2026-12-18（Asia/Shanghai）

## 结论

当前 CITY QUEST 只实现了一个 OpenAI-compatible LLM Adapter。模型名称来自 `CITYQUEST_OPENAI_MODEL`，代码不会枚举模型、探测模型能力或按 Agent 选择不同模型。当前正式配置记录为 `gpt-6.2-sol`，本轮没有调用任何真实模型 API，也没有修改项目代码、正式配置、数据库或依赖。

项目可以通过修改模型环境变量尝试兼容的替代模型，但在没有实际请求前，无法确认当前中转站是否提供该模型、是否允许 `chat.completions.parse` 使用 Pydantic structured output、是否具备足够上下文长度或是否有低延迟表现。不能把模型名称可填写误认为已经验证可用。

## 当前模型调用架构

调用入口为：

```text
POST /api/v1/itineraries/ai-plan
  → AgentRuntime
  → SuperAgentOrchestrator
  → BaseAgent.run()
  → OpenAIProvider.generate_structured()
  → AsyncOpenAI.chat.completions.parse()
  → OpenAI-compatible /v1/chat/completions
```

配置读取位置为 [config.py](/D:/vscode/project/agent-Monday/city-quest/city_quest/core/config.py)。`Settings` 使用 `CITYQUEST_` 前缀和项目根目录 `.env`。LLM 相关变量如下：

| 环境变量 | 作用 | 当前代码行为 |
| --- | --- | --- |
| `CITYQUEST_LLM_PROVIDER` | 选择 Provider | 只有 `none` 和 `openai` 两个代码分支 |
| `CITYQUEST_OPENAI_API_KEY` | OpenAI-compatible API 凭据 | 作为 `AsyncOpenAI` 的 `api_key` 传入，不写入报告或日志 |
| `CITYQUEST_OPENAI_MODEL` | 模型名称 | 原样传给 `chat.completions.parse(model=...)` |
| `CITYQUEST_OPENAI_BASE_URL` | 可选中转站 Base URL | 原样作为 SDK `base_url`，具体正式地址不写入本报告 |
| `CITYQUEST_LLM_TIMEOUT_SECONDS` | 单次请求超时 | 当前正式配置为 30 秒 |
| `CITYQUEST_LLM_MAX_RETRIES` | 项目层最大重试 | 当前正式配置为 1，剩余 Loop 时间会进一步限制可用重试 |
| `CITYQUEST_LLM_RETRY_BACKOFF_SECONDS` | 重试退避 | 由 Adapter 使用 |

`AgentRuntime` 创建一个 Provider，并把同一个 Provider 传给 Super Agent、Discovery Agent、Route 相关工作流和 WorkflowCriticAgent。Route Agent 的路线距离、耗时和几何来自 AMap Tool，不由 LLM 生成。Discovery 的地点 ID 也经过 Provider evidence 和确定性校验。

## Structured Output 和兼容性要求

OpenAI Adapter 调用 `client.chat.completions.parse()`，传入 Pydantic 模型类型作为 `response_format`。当前 Agent 使用的主要输出模型包括：

- `SuperAgentDecision`
- `DiscoveryAgentOutput`
- `WorkflowReview`
- 行程修订使用的结构化决策模型

Adapter 读取 `completion.choices[0].message.parsed`，随后再次执行 `response_model.model_validate(parsed)`。因此候选模型和中转站至少必须满足以下条件：

1. 接受 Chat Completions 兼容接口和当前 SDK 的请求格式。
2. 接受 `response_format` 的 JSON Schema 或 Pydantic parse 语义。
3. 返回可被 SDK 填充到 `message.parsed` 的结构化结果。
4. 支持当前 Pydantic schema 使用的枚举、嵌套对象、数组、可选字段和 `additionalProperties` 约束。
5. 能在当前 Prompt 和结构化 Schema 的上下文长度内返回结果。
6. 对 Super Agent 的 `call_agent`、`finish`、`fail` 等互斥字段遵守 Schema 校验。
7. 在当前中转站的模型权限、额度、区域和内容策略下可用。

只返回普通 JSON 文本但不支持 structured response format 的模型，不能直接满足现有 Adapter 合同。要支持这类模型，需要另行设计 JSON mode/文本解析适配器，这属于代码变更，本轮没有实施。

## 当前模型和已有证据

| 模型 | 当前配置状态 | Structured Output 证据 | 延迟证据 |
| --- | --- | --- | --- |
| `gpt-6.2-sol` | 正式配置 | 已在当前中转站完成真实结构化调用和 Agent 单项调用 | 已有真实样本，但多轮规划在 90 秒内不稳定 |

当前已记录的真实样本显示，Super Agent、Discovery Agent 和 WorkflowCriticAgent 单项调用均可成功，但 Provider 等待时间为秒级，五次必要 LLM 调用缺少稳定余量。该结论来自先前真实验收报告。本轮没有重复调用模型。

## 替代模型评估

项目代码只把模型名称作为字符串传递，没有模型列表接口，也没有当前中转站的能力清单。因此下面模型只能作为“需要单独确认”的候选，不能称为已验证替代方案：

| 候选类别 | 可能的配置值示例 | 当前可确认内容 | 当前无法确认内容 |
| --- | --- | --- | --- |
| OpenAI 官方支持 structured output 的模型 | `gpt-4o-mini`、`gpt-4o`、`gpt-4.1-mini`、`gpt-4.1` | OpenAI Structured Outputs 文档和模型文档是上游能力依据，且这些名称可被当前字符串配置入口传递 | 当前中转站是否暴露、是否支持 `parse`、实际延迟、额度和价格 |
| 中转站声明兼容的同系列模型 | 以中转站模型目录为准 | 若目录声明 Chat Completions 和 JSON Schema，理论上可能适配 | 声明是否覆盖 Pydantic parse、嵌套 Schema、当前模型权限和服务延迟 |
| 仅支持普通文本或普通 JSON 的模型 | 以供应商目录为准 | 可能能返回文本 | 不能直接满足当前 `message.parsed` 合同，需要新的 Adapter 或解析策略 |

上述官方模型名称是配置候选示例，不是本项目或当前中转站的可用性证明。上游参考为 [OpenAI Structured Outputs](https://platform.openai.com/docs/guides/structured-outputs) 和 [OpenAI Models](https://platform.openai.com/docs/models)。没有 API 调用和中转站模型目录，不能给出可信的低延迟排序，也不能保证任何候选能改善 90 秒规划。

## 预计配置变更

若人工批准测试替代模型，正式环境只需要在独立测试进程中改变：

```dotenv
CITYQUEST_OPENAI_MODEL=<candidate-model-name>
```

如果候选模型使用不同的 OpenAI-compatible 中转站，还需要在独立测试进程中设置对应的：

```dotenv
CITYQUEST_OPENAI_BASE_URL=<candidate-base-url>
CITYQUEST_OPENAI_API_KEY=<candidate-key>
```

这些值不应写入仓库、前端环境变量或报告。正式 `.env` 不应被替代模型试验覆盖。`CITYQUEST_LLM_PROVIDER=openai` 保持不变，因为当前代码没有第二个 Provider Adapter。

## 独立真实测试方案

替代模型测试应在临时进程中通过环境变量覆盖完成，不修改项目 `.env`：

1. 复制当前环境变量到进程内存，创建临时 SQLite 数据库并执行现有 Alembic head。
2. 设置候选 `CITYQUEST_OPENAI_MODEL`，必要时设置候选 Base URL 和测试凭据。
3. 先调用一个最小 `SuperAgentDecision` structured request，确认 HTTP 状态、`message.parsed`、Pydantic 校验和安全错误分类。
4. 分别调用 DiscoveryAgentOutput 和 WorkflowReview，使用固定、脱敏、短上下文，记录 Agent 名称、模型、总耗时、HTTP 往返、本地准备时间、Token、重试和 `is_mock`。
5. 在同一临时进程中执行一次真实 POI/路线单项请求只用于确认组合链路，不能把 Mock 结果当作 Provider 结果。
6. 最后才执行一次完整规划，确认 Discovery selected IDs、真实路线 Tool、WorkflowCritic 审核、候选日期覆盖和用户确认前的 `candidate` 状态。
7. 测试结束删除临时数据库和进程环境，不写入正式数据库和正式 `.env`。

独立测试至少重复每个 Agent 两次，再按真实服务负载决定是否进行完整规划。任何 HTTP 400 的 `unsupported_response_format`、`invalid_request`、解析失败、模型未找到、认证失败或超时，都应分别记录状态类别和脱敏摘要。

## 推荐优先验证的模型

优先验证中转站模型目录中明确同时声明以下能力的低延迟模型：Chat Completions、JSON Schema structured output、当前 Pydantic parse 兼容、足够上下文长度。若目录存在官方 `gpt-4o-mini` 或 `gpt-4.1-mini` 的可用映射，可先做它们的独立结构化单项测试，因为它们通常是比高能力模型更适合延迟基准的候选。这个建议只确定验证顺序，不代表当前中转站已经提供这些模型，也不代表它们一定比 `gpt-6.2-sol` 更快。

若中转站只提供模型名称而没有能力说明，应先完成最小 structured output 兼容性测试，再测延迟。不能直接把模型名称替换到正式配置后进行浏览器验收。

## 当前无法确认的事项

- 当前中转站实际可用的模型列表和每个模型的权限。
- 候选模型是否支持 SDK `chat.completions.parse` 的 Pydantic structured output，而不只是普通 JSON 文本。
- 候选模型的服务端排队、限流、区域路由和 P95/P99 延迟。
- 候选模型的上下文上限、结构化输出限制、价格和配额。
- 替代模型是否能在五次必要 LLM 调用总计约 70 秒以内完成，从而给 AMap、RouteCritic 和数据库留出余量。
- 不同模型是否会改变 Super Agent 决策质量、Discovery 选择质量或 Critic findings 的可靠性。

本轮没有调用真实模型 API，不消耗 API 额度。除新增本评估报告外，没有修改任何项目代码、TypeScript、正式配置、数据库结构、依赖或旧 Decision Time Machine 项目，也没有自动更换正式模型。
