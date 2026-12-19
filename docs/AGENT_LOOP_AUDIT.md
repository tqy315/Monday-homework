# CITY QUEST Super Agent Loop 与 Agent 架构只读审计

审计日期：2026-12-16。本报告追踪当前代码中的实际调用，不用类名、注释或理想架构图代替运行证据。

审计基线：Phase 2 实施前。Phase 2 已完成有限 Super Agent Loop，Phase 3 又将其接入初始 AI 多日规划。当前实现和验证结果见 `docs/PHASE_2_REPORT.md` 与 `docs/PHASE_3_REPORT.md`。

## 结论

**当前项目有可运行的通用 Agent → Tools → Critic 固定顺序工作流，也有 E3 的确定性行程协调工作流，但没有产品 API 可调用的、根据每轮状态与 Critic 反馈继续决策的 Super Agent Loop。**

通用 `SuperAgentOrchestrator.run()` 不是表面空壳：它会调用真实 LLM Provider、验证结构化工具计划、经 Tool Registry 执行授权 Tool，并真实调用 Critic。但该方法只执行一次计划器，然后一次 Critic，之后按结果分类并返回。Critic 的 findings 不会反馈给 Agent 形成下一轮。因此它属于**固定顺序、单轮的 Agent Workflow**，而不是任务定义中要求的有状态决策 Loop。AgentTask 的工具计划最多 5 次 Tool 调用，不等于最多 5 轮 Agent 决策。

当前生产 API 也没有调用 `AgentRuntime.orchestrator.run()`。因此需区分：通用 Runtime 在独立测试中真实执行，产品用户流程并未接入该通用 Orchestrator。

## 当前实际调用图

```mermaid
flowchart TD
    API[FastAPI 产品 API]
    API --> IT[ItinerarySuperAgent E3]
    IT --> RA[确定性 RouteAgent]
    RA --> RP[RoutePlanningService]
    RP --> TR[Tool Registry walking route Tool]
    TR --> AMAP[RoutingProvider / AMap]
    IT --> RC[确定性 RouteCritic]
    RC --> EI[E1 ItineraryService candidate]
    API --> ET[ExplorationTrackingService]
    ET --> DS[确定性 DiscoveryService]
    DS --> PP[PlacesProvider]

    CALLER[没有接入当前产品 API 的 AgentTask caller] -.只有直接构造调用 .-> SA[SuperAgentOrchestrator.run]
    SA --> TA[一次 ToolCallingAgent LLM 计划]
    TA --> REG[Tool Registry，按计划最多 5 个 Tool]
    REG --> OUT[收集 Tool 结果]
    OUT --> WC[一次 WorkflowCriticAgent LLM 审查]
    WC --> DONE[计算最终状态并返回]

    MCP[MCP Bridge，默认关闭] -.手工启用后注册 MCP Tool.-> REG
```

上图虚线 Generic Agent 路径是代码提供的能力，不是当前 UI 请求链路。产品路线 API 实际执行 E3 分支。移动发现 API 实际执行 `ExplorationTrackingService` 到 `DiscoveryService` 分支。

## 通用 SuperAgentOrchestrator 执行追踪

### 入口和调用者

- `city_quest/runtime.py:32-36` 创建 `SuperAgentOrchestrator` 并保存为 `AgentRuntime.orchestrator`。
- 全仓 `rg` 调用搜索只发现该对象的构造和 `tests/unit/test_agent_workflow.py`、`tests/integration/test_mcp_protocol.py` 中的直接调用。`city_quest/api/` 没有创建 `AgentTask` 或调用 `.orchestrator.run()` 的 Handler。
- `city_quest/main.py:31` 使用 `AgentRuntime(runtime_settings)`，不传 `enable_mcp=True`。

### 一次运行的真实顺序

1. `SuperAgentOrchestrator.run(task)` 生成 `RUNNING` 的 `WorkflowTaskRecord` 和 `AgentExecutionContext`（`city_quest/agents/orchestrator.py:44-65`）。
2. 它通过 `asyncio.wait_for()` 调用一次 `self.tool_agent.execute_task()`（`:66-68`）。超时上限来自 `task.timeout_seconds`。
3. `ToolCallingAgent.execute_task()` 基于权限构造一次可用工具表，调用一次 `BaseAgent.run()` 请求结构化 `AgentToolPlan`，随后按该计划顺序执行所有 Tool（`city_quest/agents/implementations.py:57-83`）。`AgentToolPlan.calls` Schema 最大 5 项（`city_quest/agents/schemas.py`）。计划中的每个 Tool 都必须同时在 Registry 可用列表和 caller 的 `allowed_tool_names` 中。
4. Orchestrator 收集 Agent、Tool 的真实返回值和 invocation record（`city_quest/agents/orchestrator.py:69-111`）。失败或超时会被捕获为 error record，之后仍进入 Critic 阶段。
5. 无论子 Agent 成功、失败或超时，Orchestrator 都按固定顺序调用一次 `WorkflowCriticAgent.run()`，传入 child result、failures 和 Tool records（`:160-170`）。它仍用 `asyncio.wait_for()` 受 task timeout 限制。
6. Critic 响应记录到 `record.review`。之后 `_task_status()` 根据 child 是否成功、是否有错误和 review.accepted 计算 `SUCCEEDED`、`PARTIAL` 或 `FAILED`（`:206-210,241-`），并返回。

### 下一步决策与终止

- 子 Agent 生成的整个 Tool 列表一次确定，代码中的 `for call in plan.calls` 只是执行 LLM 已确定的列表，不会基于每个 Tool 输出再次要求 LLM 决策。
- Tool 输出会传给 Critic，但 Critic review 不被传回 ToolCallingAgent，也没有重规划/重试分支。`accepted=false` 只会影响最终 status，不会触发新一轮。
- 通用路径没有 outer `while`、迭代状态对象、`max_iterations` 或按“目标完成”终止的条件，因为只执行一轮。执行边界是一次 child task timeout、每个 Tool 自己的 timeout、最多 5 个计划 Tool 和一次 Critic timeout。
- Provider Adapter 可以对网络错误做有界重试，但那是 HTTP/LLM 请求重试，不是 Agent Loop。

因此当前流程不是“表面 Loop”：没有重复迭代的 loop。准确描述是**一次模型计划 + 顺序执行计划工具 + 一次 Critic 的固定顺序工作流**。

## 产品 E3 行程流程不是通用 LLM Loop

真实 E3 API 路径如下。

```text
POST /api/v1/itineraries/{itinerary_id}/places/{place_id}/proposal
  -> AgentRuntime.build_itinerary_workflow(session)
  -> ItinerarySuperAgent.propose_addition()
  -> ItineraryService.record_user_selection()
  -> RouteAgent.plan_addition()
  -> RoutePlanningService 确定性插入/顺序处理
  -> Registry.calculate_walking_route
  -> 配置的 RoutingProvider
  -> ItineraryService.validate_proposal()
  -> RouteCritic.review()
  -> ItineraryService.propose() 保存候选版本
  -> API 返回 candidate/tool record
```

对应代码位于 `city_quest/api/itineraries.py:68-88`、`city_quest/agents/routes.py:235-305` 和 `city_quest/agents/routes.py:166-`。初始规划在 `routes.py:212-232` 中也采用该确定性顺序。

E3 保留了实际有价值的保护：Route Tool 只能经 Registry；路线 Provider 返回真实路线事实；`ItineraryService` 检查选择、锁定/已完成和 state_revision；确定性 Route Critic 检查路线覆盖及几何；candidate 接受前不替换 active。E3 中 `ItinerarySuperAgent` 是这条业务 workflow 的协调器，没有调用 OpenAI structured generation，也没有 outer loop。响应里的 `workflow.orchestrator="itinerary_super_agent"` 是执行类型标记，不表示通用 Orchestrator 或循环已运行。

## Discovery Agent 实际接线

`DiscoveryWorkflow.run()` 真实执行 `discover_nearby_places` Registry Tool，再把 Tool 返回的候选交给 `DiscoveryAgent.analyze()`（`city_quest/agents/discovery.py:156-198`）。Agent 的输出 ID 会与 Provider 返回候选取交集，不能产生新 Place ID。

但生产位置链路并不调用这个 Workflow。`ExplorationTrackingService.__init__()` 直接创建 `DiscoveryService`（`city_quest/services/exploration_tracking.py:45-74`），移动后 `_discover_after_position()` 直接 `await self.discovery.discover(...)`（`:153-188`）。所以当前真实附近搜索使用确定性 Discovery Service 和 Places Provider；Discovery Agent 不执行筛选或说明。

## Tool Registry

`ToolRegistry` 实际拥有工具定义名称、Pydantic input/output、permissions、timeout、origin、Mock 标记、执行记录；执行前校验输入和权限，执行后校验输出。默认 Runtime 注册的是通用 `normalize_user_text`。E3 构建 RouteAgent 时动态注册 `calculate_walking_route`，DiscoveryWorkflow 构造时动态注册 `discover_nearby_places`。

权限不是装饰性字段：ToolCallingAgent 只接收 Registry 按 permissions/allowed names 过滤的列表，调用前再校验工具名；Registry 执行时再次检查 required permissions。测试验证未授权调用被拒绝。

## MCP Client/Server

- Client 使用官方 MCP Python SDK `stdio_client`、`ClientSession.initialize()`、`list_tools()` 和 `call_tool()`（`city_quest/mcp/client.py`）。远程工具的 JSON Schema 会在 Registry wrapper 边界校验，MCP identity 以 `origin="mcp"` 保留。
- Server 使用 `FastMCP` 提供 `get_provider_readiness(capability)`，只报告配置状态，不搜索地点、不规划路线、不改变业务数据（`city_quest/mcp/server.py`）。
- `AgentRuntime(enable_mcp=False)` 默认不创建 bridge。`main.py` 用默认值，且 startup lifespan 没调用 `open()`，所以 HTTP 产品用户请求不会使用 MCP。
- `tests/integration/test_mcp_protocol.py` 覆盖了 stdio 初始化、Tool discovery、registry 权限、调用和 generic orchestrator 通过 MCP Tool 的协议通信；这些是自动化真实子进程协议测试，不等于当前 Web 流程已经接入 MCP。

## Skills 加载和作用

- `BaseAgent.run()` 在每次 LLM Agent invocation 前调用 `SkillsLoader.load_many()`，将 Skill 名称、版本和 Markdown 内容拼接进 `StructuredGenerationRequest.system_instructions`（`city_quest/agents/runtime.py:70-`）。这确实影响通用 ToolCallingAgent 与 WorkflowCriticAgent 的 LLM prompt。
- DiscoveryWorkflow 调用的 DiscoveryAgent 使用 `city_quest_general` 和 `discovery_agent` Skills。
- RouteAgent 调用 `_load_skill()` 读取 `route_agent` Skill 并记录 version；其执行动作是确定性 RoutePlanningService/Tool call，Skill 正文不参与 LLM 规划。
- Markdown Skills 本身不会执行代码，不应将“加载”描述为自动实现了 Agent Loop 或领域规划能力。

## Critic 实际反馈

存在两种不同 Critic，不能合并描述：

1. Generic `WorkflowCriticAgent` 是一次 LLM structured-output 调用，审查 Tool records 和失败 evidence。它将 review 写入最终 workflow record，没有向 Agent 反馈后续迭代。
2. E3 `RouteCritic` 是同步确定性代码，检查相邻路线段覆盖、Provider、非负距离时长和路线几何。发现 findings 时抛出异常，candidate 不会保存。它没有对 LLM 生成内容做二次评价，也不会请求新计划。

两个 Critic 的现有作用不同，后续应保留它们的边界。Agent Loop 中需增加一个可解释反馈回传路径，但不需新增第三个 Critic Agent。

## 前端 Workflow 展示与执行对应

- E3 API 返回的 `workflow` metadata、真实 Route Tool `tool_invocations`、candidate 和 Mock provenance 可以显示。
- E3 没有返回 Super Agent/子 Agent invocation records。前端 `AgentsPage.tsx:9-27` 将 Super Agent、Route Agent、Critic 状态硬编码为“已完成”，包括 Route Tool 调用列表为空时仍显示 Route Agent 已完成；`:79-95` 也固定画出三个完成步骤。这部分是基于用户操作路径的示意状态，不是后端执行事件。
- 页面展示的 Tool JSON 是后端执行记录，候选版本状态也是真实数据。因此页面是**混合展示**：Tool 和 candidate 真实，Agent 卡片状态及步骤列表不真实追踪。
- 通用 Orchestrator 的 `WorkflowTaskRecord` 没有通过产品 API 返回，也没有服务端历史库或浏览器持久化。刷新后 App 初始化 `workflow=null`。

## 核心要求符合度

| 要求 | 当前状态 | 证据 |
| --- | --- | --- |
| 通用 Multi-Agent 基础能力 | 部分符合 | ToolCallingAgent、WorkflowCriticAgent、结构化 LLM 调用、权限 Tool Registry 存在并有 unit tests。 |
| 真正有状态的 Super Agent Loop | 不符合 | 没有状态驱动的重复决策或 Critic feedback loop；通用流程仅单轮，且未接生产 API。 |
| Discovery Agent 子工作流 | 部分符合 | Agent + Tool Workflow 能单独运行并有测试，但位置发现生产链路旁路它。 |
| Route Agent 与 Critic | 符合 E3 确定性职责 | 路线 Tool 和确定性 Critic 处于用户行程候选调用链；这不是 LLM Loop。 |
| Tool Registry 权限和 Schema 边界 | 符合 | 输入、权限、超时、输出和 execution record 在真实调用路径生效。 |
| MCP 官方协议实现 | 技术实现符合，产品接线不符合 | 单测启动子进程、发现并调用真实 stdio MCP；默认应用不启动 MCP，Server 也只有 readiness capability。 |
| Skills Loader 和 prompt 注入 | Generic LLM Agents 符合 | BaseAgent 加载并注入 Skill；E3 Route Agent 仅读版本 metadata。 |
| Critic feedback/replan | 不符合 Loop 要求 | generic findings 只影响最终 status；E3 findings 导致流程失败，不触发新候选尝试。 |
| 明确有限迭代和终止 | 部分符合 | 固定流程有 timeout 与最多 5 个 Tool calls；没有 Agent iteration 上限，因为没有 Agent 迭代。 |

## 最小修改建议

1. 定义一个有限 Loop state：goal、validated context、tool/agent evidence、iteration count、critic findings、terminal reason。由 Super Agent 每轮决定 `finish`、调用现有子流程或调用一个已授权 Tool。
2. 在现有 `AgentRuntime.orchestrator`/`SuperAgentOrchestrator` 中加有上限的决策循环，而不是另造 agent 架构。每轮只收到 Tool/Agent 结构化结果和 Critic findings，再由模型决定下一步；工具仍受 Registry 权限边界约束。
3. 终止条件包括候选成功并通过 Critic、模型选择 finish、达到迭代上限、超时、不可恢复错误。Loop trace 应记录每轮 decision/status/records，并由同一 REST 响应返回。
4. 将旅行规划意图 API 接到该 Super Agent；Discovery 和 Route 作为既有子能力，预算检查先通过确定性 service/tool 提供。
5. 把前端 Agent 页面状态由返回的 records 推导。没有 invocation 的角色显示“未运行”或不展示，不以固定步骤代替。
6. 在移动 Discovery 路径决定是否需要 Discovery Agent。如果需求要求筛选/解释，就将现有 DiscoveryWorkflow 接上；如果产品只需确定性搜索，则应在架构和报告中明确它目前不参与运行，避免误称 Multi-Agent discovery。

无需增加嵌套 Loop、消息队列、第二套 Tool Registry 或服务端 Workflow 历史数据库。实际实现前应先完善每轮、Critic 反馈、停止条件的行为测试。
