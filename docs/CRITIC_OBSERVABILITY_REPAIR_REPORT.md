# Workflow Critic 状态语义与超时可观测性修复报告

完成日期：2026-12-19（Asia/Shanghai）

## 结论

已完成限定范围内的状态语义和 Provider 诊断修复。Super Agent 决策上下文和 Loop trace 现在显式记录 Critic 状态、真实审核对象及错误码。只有当前证据得到结构化 Critic 批准时，finish 才能成功。Loop deadline 在 Critic 审核中到期时会清空尚未批准的 `final_result`。

OpenAI-compatible Adapter 现在对每次请求尝试记录结构化诊断，包括成功、Provider 错误、本地请求超时以及被上层取消的请求。日志不记录 Prompt、模型原始响应、凭据或自由形式的 Provider 错误正文。当前 SDK 信息无法可靠区分连接阶段和读取阶段，因此 `timeout_stage` 写为 `unknown`。

本轮没有调用真实 LLM 或地图 Provider。项目中没有保存用户描述的那次真实 DeepSeek 超时运行日志，因此不能判断两次请求各自耗时、请求是否在连接或读取阶段等待，也不能证明 Provider 延迟已改善。

## 原有问题和根因

`AgentLoopState` 仅有 `critic_findings`。空数组既可能代表“Critic 通过且无 findings”，也可能代表“尚未执行 Critic”。成功 action 延迟审核时，Super Agent 下一轮看到空 findings，却没有状态字段说明审核尚未发生。Provider timeout 和结构化解析失败虽然会阻止当次 finish，却也没有统一的审核失败状态供下一轮读取。

现有 finish 分支在请求 Critic 后，仅根据 `prior_critic.accepted` 决定成功。Loop 超时分支在 Critic 尚未返回时保留了暂存的 `state.final_result`。新增回归测试发现并修正了这一点，确保超时后不会留下看似最终结果的数据。

Adapter 原先只在最终成功或失败日志中记录调用累计耗时和总尝试数，不能逐次比较两次请求的耗时、超时类别和请求当时的 Loop 余量。之前提供的真实失败记录未附原始请求日志或每次 attempt 元数据，因此本报告不猜测实际 timeout 来源。

## Critic 状态流转

```mermaid
stateDiagram-v2
    [*] --> not_reviewed: 初始化 / 新证据产生
    not_reviewed --> approved: Critic 返回 accepted=true
    not_reviewed --> rejected: Critic 返回 accepted=false
    not_reviewed --> review_failed: Provider 错误、Schema 错误、请求取消或 Loop deadline
    rejected --> not_reviewed: 新证据产生
    review_failed --> not_reviewed: 新证据产生
    approved --> not_reviewed: 新证据产生
```

`approved` 状态保存真实 `WorkflowReview` 和 findings。`rejected` 保存真实拒绝结果和 findings。`review_failed` 保存错误类别，findings 说明审核失败且候选不能批准。新 action 会使之前对旧证据的审核失效并重置为 `not_reviewed`。空 findings 不改变状态语义。

## 关键代码变化

| 文件 | 变化 |
| --- | --- |
| `city_quest/agents/schemas.py` | 新增 `CriticReviewStatus` 四态；`AgentLoopState` 增加 `critic_review_status`、`critic_review`、`critic_error_code`，并输出到安全 trace payload。 |
| `city_quest/agents/implementations.py` | Super Agent Prompt 明确说明各状态；`not_reviewed`、`review_failed` 和空 findings 均不能代表批准。 |
| `city_quest/agents/orchestrator.py` | 决策上下文传递状态、审核对象和错误码；审核成功/拒绝/失败时设置对应状态；新 action 清除旧审核状态；finish 必须同时满足 Critic `accepted=true` 和状态 `approved`；Loop deadline 终止时清空暂存结果。 |
| `city_quest/providers/llm/openai_adapter.py` | 每个 attempt 记录耗时、编号、限制、timeout、Loop 剩余时间、错误码、异常类型、重试状态和最终尝试标记；请求被上层取消时记录 `request_cancelled` 后继续传播取消；timeout 阶段未知时记录 `unknown`。Provider 拒绝请求的自由文本改为固定摘要。 |
| `tests/unit/test_agent_workflow.py` | 覆盖初始、批准、拒绝、失败状态，空 findings 初始状态、失败后再提 finish，以及 Loop deadline 清除结果并与 Provider timeout 区分。 |
| `tests/unit/test_llm_provider.py` | 覆盖 attempt 日志、重试编号、超时类别、剩余 Loop 时间、日志脱敏和外层 deadline 取消。 |

## 服务端候选保护

Super Agent 提出 finish 后，Orchestrator 仍通过现有 WorkflowCriticAgent 审核该 finish。只有 Critic 返回通过且状态为 `approved` 才能把 Loop 设为成功。拒绝和 Provider/schema 失败会清除暂存结果并进入后续决策或按原有终止策略结束。Loop deadline 到期会明确设为 `review_failed`，错误码为 `loop_deadline_exceeded`，同时清除 `final_result`。没有给 `accepted` 增加默认值，也没有将空 findings 映射成批准。

保留了 8 轮上限、90 秒 Loop deadline、30 秒单次 Provider timeout、有限重试以及缺少 `accepted` 时的 Critic 专用纠正重试。Critic 仍然参与审核和 Agent Loop 决策。

## Provider 诊断字段

每次请求尝试输出 `openai_structured_request_attempt` 事件，包括：

- `agent_name`、`attempt_number`、`attempt_limit`
- `request_timeout_seconds`、`elapsed_ms`、`remaining_loop_time_ms`
- `error_code`、`exception_type`、`retryable`、`final_attempt`
- `timeout_source` 和 `timeout_stage`

本地 Adapter timeout 使用 `error_code=provider_timeout`、`timeout_source=local_request_timeout`。SDK 抛出的 Provider timeout 使用 `timeout_source=provider_timeout`。Adapter 无法确定连接或读取阶段时写 `timeout_stage=unknown`。上层 deadline 取消的 attempt 记录为 `request_cancelled` 和 `caller_cancelled`，随后 Orchestrator trace 记录 `loop_deadline_exceeded`，从而与单次 Provider timeout 区分。Loop 剩余时间以调用开始时捕获的预算减去已用时间估算，超出后下限为 0。

日志只记录错误类别和异常类型，不记录异常自由文本。400 拒绝请求日志保留状态码和上游错误类别等结构化元数据，消息内容使用固定摘要。

## 自动化验证

- 定向测试 `uv run pytest tests/unit/test_agent_workflow.py tests/unit/test_llm_provider.py tests/integration/test_ai_trip_planning.py -q`：**45 passed**。
- 全量测试 `uv run pytest -q`：**178 passed**。
- 最终状态和 Provider 单元测试复跑：**31 passed**。
- `npm run check`：通过。
- `npm run build`：通过。
- `uv run python -m compileall -q city_quest`：通过。
- `uv run alembic check`：`No new upgrade operations detected.`

测试使用显式 Mock、fake client 和既有临时数据库测试设施。没有调用真实 Provider。自动化测试证明状态保护和日志字段实现，不证明真实 DeepSeek 延迟表现。

## 数据库、配置和前端影响

没有修改数据库 Schema、Migration、正式 `.env`、模型或 Provider 配置，也没有修改前端源代码。Alembic 检查没有发现新操作。前端 TypeScript 检查和生产构建通过。没有执行数据库写入或真实业务请求。

## 尚未解决的问题

- 没有用户描述的真实 DeepSeek 失败运行的原始日志，因此无法计算两次 Critic attempt 的实际耗时或余下 Loop 时间。
- `timeout_stage` 仍为 `unknown`，OpenAI-compatible SDK 暴露的信息不足以可靠断言连接或读取超时。
- 本轮没有真实 Provider 请求，不能判断 DeepSeek 的响应时间、成功率或完整规划稳定性。

## 下一次真实 DeepSeek 验收建议观察

按时间顺序关联以下日志和 trace 字段：

1. 每条 `openai_structured_request_attempt` 的 `agent_name`、`attempt_number`、`attempt_limit`、`request_timeout_seconds`、`elapsed_ms` 和 `remaining_loop_time_ms`。
2. 失败 attempt 的 `error_code`、`exception_type`、`timeout_source`、`timeout_stage`、`retryable` 和 `final_attempt`。
3. 上层取消时 Adapter 的 `request_cancelled` 记录，以及 Orchestrator Critic 完成事件的 `loop_deadline_exceeded` 或 `provider_timeout` 错误类别。
4. `critic_review_status`、`critic_error_code`、Critic invocation 状态和最终 `terminal_reason`，确认没有在未获批时留下 `final_result` 或候选。

本阶段只修复 Critic 状态语义和超时可观测性，不宣称已经解决 DeepSeek Provider 的实际响应延迟，也不宣称真实完整规划稳定性已经得到证明。
