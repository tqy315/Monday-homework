# DeepSeek 模型真实测试报告

测试日期：2026-12-18（Asia/Shanghai）

## 测试结论

DeepSeek 当前可以通过 CITY QUEST 的 OpenAI-compatible Adapter 完成 `SuperAgentDecision`、`DiscoveryAgentOutput` 和 `WorkflowReview` 的真实 Pydantic Structured Output 请求。9 次请求全部成功，`is_mock=false`，每次均为 1 次 Adapter attempt，没有解析错误或超时。

DeepSeek 的本轮单项响应速度明显快于此前 GPT 基准，但这不是严格同输入、同服务负载的配对基准。Super Agent 的三次输出通过顶层 Pydantic Schema，却没有稳定生成当前 Route Agent 所需的 `days` 参数结构，说明结构化格式兼容不等于完整业务合同兼容。

结论是：建议继续进入一次隔离环境的真实完整旅行规划测试，不建议仅凭本轮结果宣布正式模型替代已经完成。此轮没有修改正式 `.env`、代码、数据库或依赖。

## 当前配置

测试进程读取到的配置状态如下：

| 配置项 | 实际状态 |
| --- | --- |
| `CITYQUEST_LLM_PROVIDER` | `openai` |
| `CITYQUEST_OPENAI_MODEL` | `deepseek-v4-flash` |
| `CITYQUEST_OPENAI_BASE_URL` | 已配置，只在本地测试使用，报告不写完整地址 |
| 服务商域名 | `api.deepseek.com` |
| `CITYQUEST_LLM_TIMEOUT_SECONDS` | 30 秒 |
| `CITYQUEST_LLM_MAX_RETRIES` | 1 |
| API Key | 已配置，未输出 |

本轮通过独立 Python 进程设置 `CITYQUEST_APP_ENV=test` 和临时数据库路径运行。测试没有建立数据库连接，也没有创建旅行、地点、行程或用户数据。正式 `.env` 保持不变。

## 测试方法

测试直接使用现有 `OpenAIProvider.generate_structured()`，没有修改 Adapter，也没有增加正式测试文件。每类 Agent 执行 3 次：

- Super Agent 使用当前 `SuperAgentDecision`，提供 Discovery 已成功的 Loop state，要求选择下一步 Route Agent。
- Discovery Agent 使用当前 `DiscoveryAgentOutput`，提供 3 个固定的脱敏 Provider 候选，只允许从输入 ID 中选择。
- WorkflowCriticAgent 使用当前 `WorkflowReview`，执行两次正常证据案例和一次明显缺失必去地点、缺少路线证据的错误案例。

Adapter 记录了模型、总耗时、HTTP hook 耗时、Token、重试次数、响应模型和 `is_mock`。API Key、Authorization Header、完整请求地址和原始敏感响应没有写入报告。

## DeepSeek 真实结果

| Agent | 次数 | 成功 | 最快 | 最慢 | 平均 | 平均输入 Token | 平均输出 Token | Mock |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Super Agent | 3 | 3/3 | 1.466 秒 | 2.437 秒 | 1.873 秒 | 1,214 | 281 | 全部 `false` |
| Discovery Agent | 3 | 3/3 | 0.961 秒 | 1.535 秒 | 1.267 秒 | 505 | 193 | 全部 `false` |
| WorkflowCriticAgent | 3 | 3/3 | 2.994 秒 | 5.868 秒 | 4.132 秒 | 985 | 738 | 全部 `false` |

所有请求 `attempts=1`，没有发生重试或超时。样本量为 3，不能据此声称 P95 或 P99 延迟。

### HTTP 与本地处理

本轮 Adapter HTTP hook 测得的平均 HTTP 往返约为：Super Agent 0.258 秒、Discovery Agent 0.107 秒、WorkflowCriticAgent 0.159 秒。对应的 Adapter 总耗时分别为 1.873、1.267 和 4.132 秒。差值包含 SDK 响应解析、Pydantic 结构化处理和本地 Provider 开销，不能简单解释为纯服务器排队时间。

当前 DeepSeek 请求的 HTTP hook 时间明显短于总 Adapter 时间，和此前 GPT 测试中 HTTP 往返占主要耗时的情况不同。需要更长样本或供应商端 trace 才能判断中转站是否使用了异步排队、响应缓冲或其他本地 SDK 处理路径。本轮没有把差值伪称为服务端延迟。

## Structured Output 兼容性

### Super Agent

3/3 请求返回 `message.parsed` 并通过 `SuperAgentDecision` Pydantic 校验。输出动作均为合法的 `call_agent`，目标均为 `route_agent`，没有额外字段或字段缺失。

业务质量存在风险。三次输出的 `arguments` 使用了 `selected_place_ids`、`place_ids` 或旅行请求等不同形状，没有生成当前初始规划 Route Agent 要求的 `{"days": [...]}` 计划。顶层 Schema 合法，但真实 Loop 将由 Route Agent 输入校验拒绝这些参数。该问题必须在完整规划测试中继续验证，不能由本轮的 Schema 通过掩盖。

### Discovery Agent

3/3 请求返回 `DiscoveryAgentOutput` 并通过 Pydantic 校验。每次选择的 ID 都是输入候选的子集，均选择了 3 个候选，没有生成新的 ID。筛选数量和 ID 约束满足测试要求。

模型返回的中文解释在 PowerShell 输出中出现乱码，结构化字段和 ID 没有乱码导致的校验失败。正式 UI 是否显示正确中文仍应在应用实际响应链路中复核。

### WorkflowCriticAgent

3/3 请求返回 `WorkflowReview` 并通过 Pydantic 校验：

- 正常案例 1：`accepted=true`，识别 Provider 来源、必去地点、日期和路线 Tool 证据。
- 错误案例：`accepted=false`，识别遗漏必去地点、路线证据为空、Route ID 与 Discovery 选择不一致、Tool 证据缺失。
- 正常案例 2：`accepted=true`，同时指出第二天零距离路线和按日期聚合导致的证据粒度限制。

这表明 Critic 能区分明显正常与错误证据。测试没有验证其在真实完整 Loop 中收到所有最终字段后的行为。

## 与 GPT 基准对比

此前真实 GPT 基准为：Super Agent 16.547 秒、Discovery Agent 17.583 秒、WorkflowCriticAgent 22.126 秒。与本轮 DeepSeek 样本对比如下：

| Agent | GPT 平均 | DeepSeek 平均 | 表面耗时变化 | 备注 |
| --- | ---: | ---: | ---: | --- |
| Super Agent | 16.547 秒 | 1.873 秒 | 约低 88.7% | 输入上下文和服务负载不完全相同，且 DeepSeek 参数合同质量有风险 |
| Discovery Agent | 17.583 秒 | 1.267 秒 | 约低 92.8% | 固定候选测试更短，ID 子集约束通过 |
| WorkflowCriticAgent | 22.126 秒 | 4.132 秒 | 约低 81.3% | Critic 测试上下文比此前完整规划基准更短 |

这些数值只能作为方向性比较。GPT 基准来自之前完整 Agent 上下文和不同时间的真实请求，DeepSeek 本轮使用脱敏固定上下文，不能直接推导完整规划会按相同比例提速。

如果 DeepSeek 在真实完整规划中保持本轮大致延迟，五次 LLM 调用理论上会有明显余量。但 Super Agent 必须生成实际 `days` Route 输入，且 POI/路线 Provider、Critic、数据库和模型输出质量仍需端到端验证。

## 真实失败和超时

本轮 9 次请求没有失败、超时、重试、HTTP 错误或 Pydantic 解析错误。此前对错误模型名 `DeepSeek-V4.1-Flash-1214` 的单次测试曾返回 `invalid_request`，中转站明确提示可用模型名为 `deepseek-flash` 和 `deepseek-v4-pro`。随后当前配置使用 `deepseek-v4-flash` 并通过真实结构化测试。本轮没有修改模型配置，因此测试读取的是用户当前已配置的模型。

## 是否建议进入完整旅行规划测试

建议进入。原因是三类 Agent 的真实 Structured Output 均通过，速度样本显著低于此前 GPT 基准，Critic 能识别正常和错误证据。下一步必须在临时 SQLite 和真实 AMap Provider 上执行一次完整规划，并重点观察 Super Agent 是否能生成当前 Route Agent 合同要求的 `days` 结构、Discovery selected IDs 是否保持一致、真实路线是否成功、最终 Critic 是否通过以及候选是否等待用户确认。

## 是否建议正式切换模型

不建议仅凭本轮单项测试直接宣布正式切换完成。可以把 DeepSeek 作为优先的完整规划验证候选。正式切换前至少需要一次真实完整规划成功、一次错误约束被 Critic 拒绝、候选日期覆盖通过、真实路线证据通过，以及确认前端和 Agent 页面能正确显示结果。Super Agent 参数合同风险必须先解决或由真实完整测试证明当前模型会在实际 Prompt 下输出合法 `days`。

## 范围确认

- 未修改 Python、TypeScript 或业务架构。
- 未修改正式 `.env`。
- 未修改正式数据库或数据库结构。
- 未产生正式旅行、行程或用户数据。
- 未修改 90 秒 deadline、30 秒单次 timeout、Agent、Critic、Route Provider 或前端。
- 未使用 Mock 结果冒充真实 Provider 结果。
