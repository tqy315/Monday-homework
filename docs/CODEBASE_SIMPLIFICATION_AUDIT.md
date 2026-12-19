# CITY QUEST 全项目只读代码精简审计

审计日期：2026-12-16。范围为当前 `city-quest` 工作目录的实际 Python、TypeScript、CSS、测试、Skills、迁移和文档。Decision Time Machine 只视为同级历史目录，本次没有读取它的代码或运行它。

本报告只提出后续处理建议。本次未修改应用、测试、数据库、依赖、配置或启动脚本。

## 当前规模与统计口径

| 分类 | 文件数 | 物理行数 | 口径 |
| --- | ---: | ---: | --- |
| 后端应用与 Alembic | 94 | 8,327 | `city_quest/` 和 `alembic/` 下 `.py`，排除 `__pycache__` |
| 前端应用 | 17 | 4,774 | `frontend/src/` 下 `.ts`、`.tsx`、`.css`，排除 node_modules、dist 和 TypeScript 构建状态文件 |
| 测试 | 23 | 3,489 | `tests/` 下 `.py`，排除 `__pycache__` |
| Markdown Skills | 5 | 70 | `city_quest/skills/` 下 `.md`，作为应用行为素材单独统计 |
| 原有项目文档 | 18 | 984 | 开始审计时 `docs/` 下已有 `.md`，不含本次新增报告 |
| 根 README | 1 | 42 | 与 `docs/` 分开统计 |

后端和前端应用源码共 111 个文件、13,101 行。测试单独为 23 个文件、3,489 行。Skills 与项目文档均未计入应用源码行数。物理行数包括空行和注释，不等于逻辑代码量。审计完成时 `docs/` 共 21 个 Markdown 文件、1,213 行，其中本次三份报告共 229 行。

结构简图：

```text
city_quest/
  api/             FastAPI 路由、请求响应和异常处理
  agents/          通用 Agent Runtime、DiscoveryWorkflow、E3 Route workflow
  core/            配置、错误、日志、Request ID
  domain/          Place、Itinerary、Discovery、位置和 Provider contracts
  db/models/       SQLAlchemy 实体
  repositories/    SQLAlchemy 查询及事务持久化边界
  services/        Place、Discovery、Itinerary、Route、Trail、Arrival 业务
  providers/       AMap POI/Route、OpenAI 和坐标相关 Provider 实现
  skills/          Markdown 行为约束和 Loader
  tools/           校验、权限、超时和执行记录
  mcp/             MCP stdio Server 与 Client Bridge
frontend/src/      React 页面、统一 API Client、AMap 适配器和样式
tests/             unit 和 integration 测试
alembic/           0001 至 0007 数据库迁移
```

运行中的 SQLite 通过只读连接确认位于 Migration `20261216_0007`，表包含 `trips`、`itineraries`、`itinerary_versions`、`route_segments`、`exploration_sessions`、`trail_points` 和 `arrival_events`。本次只查询了 schema 与版本，没有读取或写入业务记录。

## 模块职责与调用事实

### Agent 和工作流

- `city_quest/agents/orchestrator.py:44` 的 `SuperAgentOrchestrator.run()` 执行一次 `ToolCallingAgent.execute_task()`，随后执行一次 `WorkflowCriticAgent.run()`，生成状态后返回。
- `city_quest/agents/implementations.py:75` 的循环遍历 LLM 一次性生成的 `plan.calls`，逐个经 Tool Registry 执行。`AgentToolPlan.calls` 最多 5 项。这是一个有界工具批次，不会把工具结果交回 Super Agent 以便重新决策。
- `city_quest/agents/routes.py:212` 的 `ItinerarySuperAgent.create_initial()` 和 `:235` 的 `propose_addition()` 执行专用于行程的确定性 E3 流程。路线由 `RouteAgent`、注册路线 Tool、`RoutePlanningService` 和确定性 `RouteCritic` 负责。它不调用通用 LLM Agent Loop。
- `city_quest/agents/discovery.py:156` 定义了真实 `ToolRegistry -> DiscoveryAgent` 的 `DiscoveryWorkflow`。但 `city_quest/runtime.py:59` 只提供构造它的方法，位置路径 `city_quest/services/exploration_tracking.py:153-188` 直接调用 `DiscoveryService.discover()`。因此生产移动请求没有经过 Discovery Agent。
- `city_quest/agents/implementations.py:105` 的 `ReadOnlyAnalysisAgent` 在当前仓库没有调用点。它可能是将来可复用的公开组件，不能只凭无内部引用就直接删掉。

### Tool Registry、MCP 和 Skills

- `city_quest/tools/registry.py:106-` 的 Registry 执行 Pydantic 参数校验、权限检查、超时、返回 Schema 校验和调用记录，是路线/MCP 边界所需能力。
- `city_quest/tools/defaults.py:43-` 默认只注册通用 `normalize_user_text` 工具。它没有城市探索语义，也没有被当前 API/前端调用。E3 Route Agent 与 DiscoveryWorkflow 各自按需注册业务 Tool。
- `city_quest/mcp/client.py` 使用官方 Python MCP SDK 的 stdio transport、协议初始化、工具发现和 `call_tool()`，并将远端工具包装到本地 Registry。`tests/integration/test_mcp_protocol.py` 确实启动独立 MCP 子进程并调用真实协议。
- `city_quest/mcp/server.py` 当前只有只读 `get_provider_readiness` capability 工具，不提供 POI、路线或行程业务动作。
- `AgentRuntime` 默认 `enable_mcp=False`（`city_quest/runtime.py:20-37`），而 `city_quest/main.py:31` 以默认参数构造 runtime，应用 lifespan 也没有调用 `agent_runtime.open()`。因此 MCP 协议实现真实存在，但默认 CITY QUEST Web 服务没有打开 MCP Client。
- `city_quest/agents/runtime.py:70-` 的 `BaseAgent.run()` 每次执行都加载声明的 Markdown Skills，并把 Skill 内容加入 structured generation 的 system instructions。Skill Loader 在通用 Agent 执行中有实际作用。确定性 Route Agent 虽会读取 `route_agent` Skill 元数据，但它的路线事实由代码和 Provider 决定，Skill 不会转化为 LLM 决策。

### Provider、行程和前端

- POI、路线、LLM 各有 Protocol/Factory/Adapter，并保留 Mock 和未配置错误边界。AMap POI 与 Route Adapter 分开解析不同响应，但重试、错误转换和 HTTP 生命周期存在相似实现。已有共享 `AmapUsageTracker` 和日志脱敏过滤器。将来若精简，需保留两类 API 的独立契约和不同错误字段，不能合并成难以理解的通用 Adapter。
- E1 `ItineraryService` 有行程状态、候选版本、保护约束、乐观并发、接受/拒绝/撤销。E3 复用该服务，没有发现第二套行程数据库或版本状态机。当前 API 只公开创建初始行程、显式添加地点候选、查询当前/历史版本、接受/拒绝。多个 E1 手动状态方法尚无 API/UI 入口，但不是重复状态系统。
- 前端有单一 API Client、共享类型和独立 `AmapView`。各页面没有直接重复 fetch 逻辑的明显证据。地图组件负责 SDK 加载、坐标转换请求和多个图层，属于较多职责，但当前只有一个地图 Adapter，暂无理由拆成多层地图框架。
- `frontend/src/pages/AgentsPage.tsx:9-27,79-95` 根据固定流程文字生成 Agent 状态和步骤。只有候选响应中的 Tool 记录是真实执行明细。该页并非纯静态页面，但阶段和三个 Agent 的“已完成”状态并不从 Agent invocation 记录推导。

## 精简及处理建议

| 优先级 | 当前实现和问题 | 使用情况与影响 | 建议、预计收益和风险 |
| --- | --- | --- | --- |
| P0 | `frontend/src/map/AmapView.tsx:82-110,252-272` 在地图容器挂载前检查 `element.current`，见 [地图验收报告](REAL_PROVIDER_ACCEPTANCE_REPORT.md)。 | 当前浏览器加载 SDK 后仍卡在 loading，地图主功能不可用。 | 最小修改是先挂载地图容器，再执行依赖该 DOM 节点的 SDK 初始化，并分开表达 SDK 加载和地图实例已初始化状态。收益是恢复核心地图；风险是 AMap 初始化生命周期与 React StrictMode 清理需要回归验证。保留独立 Adapter。 |
| P0 | Generic Super Agent 只有一次模型规划、一次工具批次、一次 Critic；Critic 结果不反馈给下一轮，应用没有调用该 API 的入口。 | 当前 CITY QUEST 用户交互不运行此通用 Loop。 | 先确定要交付的有状态、有限次数 Agent Loop，再把旅行任务路由接入。每轮需要输入状态、动作选择、工具/子 Agent 结果、Critic findings 和明确终止条件。复用现有 Registry、Skills、Provider、Trace，避免另建 Agent 基础设施。收益是满足核心架构要求；风险在于失败、预算与版本写入需要边界测试。 |
| P1 | `test_itineraries.py:348,385` 定义同名 `test_stop_progress_transitions_and_pending_candidate_isolation`。Python 后一个定义覆盖前一个。 | 一个测试函数体没有被 pytest 收集，降低状态约束覆盖。 | 将两个场景合并或改名。收益是恢复原有覆盖；风险低。 |
| P1 | 两个 MCP 测试假设子进程中的 `places` provider 必定为 `none`（`tests/integration/test_mcp_protocol.py:60-94,123-147`），实际 MCP Server 重新读取根 `.env`。 | 本机真实 Provider 已启用时，本次全量 pytest 中这两项失败。临时把父测试进程 Provider 变量设为 `none` 后仍失败，证实 MCP stdio 子进程仍读取项目 `.env`。 | 使 MCP Server 的配置来源可以注入，或为测试提供隔离的项目配置，不修改 `.env`。收益是测试结果独立于开发者密钥；风险低到中，需避免测试启动真实 API。 |
| P1 | `AgentsPage.tsx:9-27,79-95` 把 Super Agent、Route Agent、Critic 全部标记为已完成，并用固定文本画出每一步。 | E3 返回的 `tool_invocations` 和 candidate 是真实数据，但 Agent workflow 没有 invocation list，且 Route Critic 是同步确定性函数。 | 让该页只显示真实 workflow 类型、Route Tool 调用记录、确定性 Critic 结果和候选状态。若以后有真实 Agent loop，再显示其 invocation records。收益是准确可解释；风险低。 |
| P1 | `README.md:63-69` 仍称真实地图、动态发现、行程、移动、到达和前端属于未来阶段。`PROVIDER_CONFIGURATION.md:3,14,61` 仍称未发生真实 Provider 调用。与阶段报告及 `REAL_PROVIDER_ACCEPTANCE_REPORT.md` 当前证据冲突。 | 用户按 README/配置文档会得到过时的系统状态。 | 后续更新 README 和 Provider 状态，保留历史 Phase 报告的历史语境。收益是运行和验收说明一致；风险低。 |
| P2 | `ReadOnlyAnalysisAgent` 没有内部调用点；默认 `normalize_user_text` 是通用文本示例，与旅行领域无关。 | 两项不是核心产品能力，且默认注册的通用工具使 Registry 看起来已经有领域工具。 | 在 Loop 接入设计中决定移除、保留为 runtime 示例或换成有实际产品调用的确定性工具。先查外部导入者再删除。收益是缩小认知面；风险是公开类/工具名可能被课程脚本调用。 |
| P2 | AMap POI 与 Route Adapter 分别实现 HTTP 请求、错误映射和有界重试。 | 规则有重叠，但接口、响应体、错误码、route_not_found 语义不同，边界测试覆盖较广。 | 先量化重复片段，再考虑提取很窄的 HTTP retry helper。不要合并两套响应解析或错误合同。收益有限；抽象过度会增加跨 Provider 跳转。 |
| P2 | Service/Repository 文件数量较多，部分健康检查和读取方法薄。 | Place/Itinerary/Exploration 写入都需要事务、比较并交换或去重逻辑，不能据“薄”直接判断冗余。 | 保持现状；只有确认一个 Service 只转发、且没有错误映射或业务边界时才合并。风险是违反 API→Service→Repository 分层和事务所有权。 |
| 不建议修改 | E1 版本机制、坐标转换、Provider Protocol、MCP SDK Bridge、Tool 权限/Schema/timeout、Markdown Skills Loader、F2 discontinuity、F3 arrival 幂等。 | 多个阶段通过迁移和端到端/单元测试使用。 | 保留现有核心职责，不以减少文件为目标删除。 |

### 其他代码状态

- 同名测试函数是确认的无效测试定义。当前证据没有发现可安全确认删除的业务模块。
- `ReadOnlyAnalysisAgent` 和 `normalize_user_text` 是“仓库内部没有产品调用”的候选冗余，而不是可以无风险删除的已废弃模块。
- `AmapView` 的 `AMapApi.Pixel` 类型和 `MapInstance.setZoom` 类型成员在该组件中没有使用；这是很小的类型声明冗余，不构成优先事项。
- 本次没有运行全项目死代码扫描、npm 依赖审计或外部 Python import 使用统计。因此不对其它动态注册、依赖或公共 API 宣称无用。

## Git 与环境安全

当前 `city-quest` 目录不是 Git working tree。`git status`、`git rev-parse` 和 `git check-ignore` 均无法完成。因此本次不能确认 `.env`/`frontend/.env` 当前 Git index 状态，也不能检查变更文件列表或旧项目变更。根 `.gitignore` 有 `.env` 规则；这是静态文件规则证据，不等于 Git 实际忽略或未被跟踪的证据。审计期间没有读取或输出任何环境变量值。

## 推荐实施顺序

1. 修复并验收地图容器初始化 Bug。
2. 使 MCP 测试隔离配置并恢复同名测试场景，再跑全套测试。
3. 先设计并实现明确的 Super Agent Loop，再复用它接入旅行规划意图和 Domain Tools。为每次迭代记录所见状态、决策、工具/Agent 调用、Critic 反馈和终止原因。
4. 用 E1-E3 现有版本服务承载 AI 初始候选、自然语言变更和手动地点/顺序修改，不再创建第二套行程模型。
5. 加入可信费用来源和确定性预算汇总/超限检查；数据需带真实、估算、未知来源状态。未有可信价格时明确显示未知。
6. 补本地 Workflow 结果持久化、服务端按会话清空 Trail API，以及真实景点图片来源/版权元数据；这些分别需要前端状态、Trail Repository/Router 和 Place 图片合同及来源策略。
7. 真实 AMap/LLM 线上测试与完整端到端验收保持分开记录；当前已有真实 Provider 接口验收报告，地图 UI 尚未通过。
8. 更新与实际 Phase 状态冲突的 README 和 Provider 文档，再准备课程演示材料。

是否新增数据库迁移需在实施前判断：预算行项目、照片来源、Trail 删除若仅按探索会话删除可利用现表，但图片或费用事实要持久化则大概率扩展 Place/ItineraryVersion schema；Workflow 回显明确不建立服务端历史数据库，按产品约束使用浏览器本地存储。
