# CITY QUEST Phase 2 报告

日期：2026-12-16

## 1. 完成范围

本阶段将共享 `SuperAgentOrchestrator` 从一次性 Tool 计划改为有限状态循环。每轮只请求一个结构化 `SuperAgentDecision`，执行一个经过授权的 Tool 或子 Agent，调用 `WorkflowCriticAgent` 审核证据，再把有界的执行结果和 Critic findings 送入下一轮。Loop 结束时返回明确状态和 terminal reason。

本阶段接入了现有的行程地点候选接口。用户明确选择地点后，接口运行 Loop，要求 `route_agent` 调用已有的确定性 Route Agent。Route Agent 继续通过 Tool Registry 使用步行路线 Tool，E1 的候选验证和确定性 `RouteCritic` 仍在候选写入前执行。Loop 成功后候选版本仍等待用户确认。

本阶段没有实现完整 AI 旅行规划、多日规划、预算、对话式修改、Guide Agent 或 Phase 3 功能。没有新增数据库表和 Migration。

## 2. 核心文件

- `city_quest/agents/schemas.py` 增加 Loop 状态、动作、终止原因、执行结果和 Trace 结构化模型，并在 Agent invocation 保留 Mock 来源标记。
- `city_quest/agents/orchestrator.py` 实现有界决策、执行、Critic 反馈、取消、超时、重复动作保护和 API 安全 Trace。
- `city_quest/agents/implementations.py` 让 `ToolCallingAgent` 每轮返回一个 `SuperAgentDecision`，并限制输入上下文大小。
- `city_quest/core/config.py`、`city_quest/runtime.py` 和 `.env.example` 增加可配置的 Loop 迭代与运行时间限制。
- `city_quest/agents/routes.py` 在地点候选路径中调度共享 Loop 和现有 Route Agent，保留 E1/E3 的候选保护。
- `city_quest/skills/tool_use_safety.md` 将工具安全 Skill 授权给实际的 `super_agent` 名称。
- `frontend/src/api/types.ts` 增加 Loop Trace、Agent invocation 和终止状态类型。
- `frontend/src/pages/AgentsPage.tsx` 依据后端真实 Trace、Agent/Tool 记录和 Critic findings 展示执行状态。
- `frontend/src/styles.css` 增加 Trace、调用记录和 findings 的展示样式。
- `tests/unit/test_agent_workflow.py` 覆盖多轮反馈、Critic findings、子 Agent、Tool 授权、重复动作、迭代上限、无 Provider 和超时。
- `tests/integration/test_mcp_protocol.py` 更新为逐轮 `SuperAgentDecision`，继续验证真实 MCP stdio 协议和 Registry 边界。
- `tests/integration/test_frontend_api.py` 使用明确标记的 Mock LLM 验证产品 API 的 Loop 端到端调用和真实事件顺序。
- `README.md`、`docs/ARCHITECTURE.md`、`docs/PROVIDER_CONFIGURATION.md` 更新为当前实现。

## 3. 实际 Loop 运行示例

以下记录来自 `tests/integration/test_frontend_api.py` 的产品 API 测试，模型和路线 Provider 都明确标记为 Mock。

1. 第 1 轮 Super Agent 返回 `call_agent(route_agent)`，参数是用户明确选择的 Place ID。
2. Route Agent 调用 `calculate_walking_route` 注册 Tool。Tool 通过 Mock Routing Provider 返回路线距离、耗时和几何，E1 验证和确定性 Route Critic 通过。
3. Loop Critic 审核 Route Agent 结果并返回 accepted。
4. 第 2 轮 Super Agent 读取上一轮 Agent 结果、Tool 记录和 Critic 结果，返回 `finish`。
5. Loop Critic 审核 finish 提案并返回 accepted。
6. Loop 以 `succeeded` 和 `success` 结束，创建 candidate 版本。当前 active 版本保持不变，用户仍需调用现有 accept 接口。

该测试的事件顺序包含 `loop_started`、每轮 `decision_started`/`decision_completed`、`agent_started`、Route Agent 内部的 Tool 开始和结束、`agent_completed`、两轮 Critic 事件以及 `loop_completed`。事件由后端真实执行生成，前端不制造事件。

## 4. 真实性和边界检查

- 有真实状态循环：是，`AgentLoopState` 在一次调用期间持续更新。
- 每轮重新请求模型决策：是，每轮调用 `ToolCallingAgent.decide_next()`。
- Critic findings 进入下一轮：是，保存在 `critic_findings` 并进入下一次结构化请求上下文。
- 动态选择 Tool 和子 Agent：是，动作模型支持 `call_tool` 和 `call_agent`，并由 Registry/任务授权检查。
- 明确终止条件：是，支持成功、失败、Provider 错误、取消、超时、重复动作和最大迭代次数。
- 最大迭代次数：默认 6，配置硬上限 8。执行时同时受任务超时和 Runtime 上限约束。
- 真实 Trace：是，Trace 记录来源于后端 Loop 执行，敏感字段和原始完整任务不进入 API Trace。
- 产品 API 接入：是，地点候选接口已经调用共享 Loop。
- 路线事实来源：仍由 E2 Routing Provider 和注册 Tool 提供。测试使用 `is_mock=true` 的明确 Mock Provider，没有冒充高德线上调用。
- Critic 边界：通用 Loop 使用 `WorkflowCriticAgent`。E3 的 `RouteCritic` 仍是确定性代码，报告和 UI 不把它描述成 LLM 调用。
- 长期历史：没有新增工作流历史数据库，Trace 只随当前 API 响应返回并由当前浏览器保存。

## 5. 验证结果

- Phase 2 聚焦测试：16 passed。
- 全量 pytest：136 passed。
- TypeScript 检查：`npm.cmd run check` 通过。
- 前端生产构建：`npm.cmd run build` 通过，Vite 生成生产资源。
- Python 编译：`python -m compileall -q city_quest alembic` 通过。
- Alembic：`python -m alembic check` 通过，输出 `No new upgrade operations detected.`，没有新增 Migration。
- MCP 子进程协议测试继续通过，并使用隔离的 Provider 环境。

本阶段没有进行付费 LLM 或高德线上调用。产品端到端测试使用显式 Mock LLM 和 Mock Routing Provider，响应和事件均保持 `is_mock` 标识。

## 6. 未完成事项

当前 Loop 仍是同步 HTTP 请求内的有界执行。没有服务端持久化历史、后台队列、SSE 推送或取消 API。Loop 也没有扩展为完整旅行规划、预算或自然语言行程编辑。这些内容属于后续产品阶段，当前不影响地点候选的多轮协调演示。

## 7. 阶段停止边界

Phase 2 已完成并停止。没有开始 Phase 3，没有修改旧 Decision Time Machine 项目，没有迁移旧决策业务代码，没有新增数据库结构。

