# CITY QUEST Phase 7 审计报告

审计日期：2026-12-17  
审计范围：当前 `city-quest` 工作目录中的 Python 应用、Python 测试、前端源码、Alembic Migration、依赖清单和项目文档。旧 Decision Time Machine 目录不在审计与修改范围内。

## 审计方法与口径

先读取 README、架构与 Provider 文档、Phase 3–6 报告及已有代码审计材料，再沿 FastAPI Router、Runtime composition、Service、Repository、Provider、Agent Loop 和前端调用路径检查当前实现。旧 `CODEBASE_SIMPLIFICATION_AUDIT.md`、`PRODUCT_GAP_AUDIT.md` 和 `AGENT_LOOP_AUDIT.md` 日期为 2026-12-16，内容反映较早阶段，作为历史线索而非当前结论。

代码行数按工作树中的文本行统计。Python 应用统计 `city_quest/**/*.py`，测试统计 `tests/**/*.py`，前端统计 `frontend/src` 下 `.ts`、`.tsx`、`.css`。排除了虚拟环境、`node_modules`、构建目录、缓存、`__pycache__`、生成文件与第三方代码。Python 测试数量按 `uv run pytest --collect-only -q` 的实际收集数统计。源码文件数量只计入上述应用、测试、前端源码和 Migration 文件，不含文档、依赖目录及构建输出。

## 项目规模

| 范围 | 文件数 | 代码行数 |
| --- | ---: | ---: |
| Python 应用 | 93 | 11,387 |
| Python 测试与共享配置 | 26 | 4,908 |
| 前端 TypeScript/TSX/CSS | 18 | 6,349 |
| Alembic Migration | 9 | 未并入应用代码统计 |
| pytest 收集用例 | 162 | — |

主要后端目录共 11 个，包括 `agents`、`api`、`core`、`db`、`domain`、`mcp`、`providers`、`repositories`、`services`、`skills`、`tools`，另有 `runtime.py` 与应用入口。Python 测试包括 12 个 unit 文件、13 个 integration 文件及 1 个共享配置文件；另有 1 个 Node 前端快照测试文件。前端主要包含 8 个页面、地图组件、共享 Layout、API Client/类型、App 状态和工作流快照状态。

## 架构与重复实现检查

| 检查项 | 当前发现 | 处理判断 |
| --- | --- | --- |
| 预算计算 | `BudgetService` 位于 `city_quest/services/budgeting.py`，Runtime 把同一服务提供给 Loop 的预算 Tool；行程创建/修订由各自协调流程调用该服务。 | 属于确定性领域服务加多个工作流入口，不是多套计算实现。保留。 |
| 行程版本创建 | `ItineraryService.propose()`、`accept()`、`reject()`、`undo()` 集中处理版本状态和约束；TripPlanning、Route、Revision Agent 负责生成各自候选输入。 | 候选生产职责不同，持久化/确认边界共享。保留现状。 |
| 路线计算 | AMap Adapter 解析供应商路线；`RoutePlanningService` 管理候选路线和顺序；修改与 Trip Planning 组装路线结果。坐标距离另有共享 `domain.discovery.distance_m()`，用于发现和到达。 | 路线 Provider、确定性行程编排与测地距离含义不同，不能合并成单一实现。未发现第二套步行 API Adapter。 |
| Discovery | `DiscoveryService` 负责 Provider 查询和持久化状态；`DiscoveryWorkflow` 通过 Registry 调用 Tool 并可运行 Discovery Agent；移动路径复用 `ExplorationTrackingService` 和同一个 DiscoveryService。 | 自动移动发现与 Agent 搜索工作流入口不同但复用服务/Registry，保留。 |
| Tool Registry | 核心注册与授权执行逻辑只有 `city_quest/tools/registry.py`。动态注册工具仍进入该 Registry。 | 未发现重复 Registry。保留。 |
| Agent 调用 | `AgentRuntime` 组装 Provider、Registry、Skills 和 `SuperAgentOrchestrator`；工具执行在 `ToolRegistry`；业务工作流在 Route/Trip Planning/Revision 协调器。 | 有不同层级，但调用记录、权限边界与 Loop 状态各有职责。没有证据支持合并。 |
| Super Agent Loop | `agents/orchestrator.py` 使用有限迭代、逐轮结构化决策、Tool/子 Agent 执行、Critic review、反馈上下文、deadline、取消、重复动作防护和终止状态。Phase 3 报告记录产品 AI 规划集成与 Mock Loop 证据。 | 旧 Agent Loop 审计结论已过时。必须保留真实有限 Loop，不能改写为固定链路。 |
| 配置 | `core/config.py` 是后端 Settings 入口；前端 API 地址与地图 SDK 配置由 Vite `import.meta.env` 读取；MCP Server 通过同一 Settings 构造。 | 按运行边界存在前后端配置入口是必要的，未发现重复后端设置系统。保留。 |
| API 错误 | `api/errors.py` 安装统一异常映射；具体 Service/Provider 抛出领域或 Provider 错误。 | 分层错误转换不是重复映射，保留。 |
| 前端类型与状态 | `api/types.ts` 是共享 API 类型；`App.tsx` 持有跨页面探索、行程、发现、轨迹和工作流状态；`workflowSnapshot.ts` 负责受限的浏览器展示快照。 | 快照与当前服务端状态职责不同，保留。未发现重复 API Client。 |

## 无用代码、依赖与复杂度

### 依赖核查结论

- `httpx2>=2.18.1` 在应用和测试中没有直接 import，但 Starlette `TestClient` 通过兼容层动态检查该依赖。移除后全量 pytest 虽然仍通过，却产生了 Starlette 弃用警告，明确建议安装 `httpx2`。这属于动态测试用途，不能作为无用依赖删除。Phase 7 实施期间已恢复原依赖声明和锁文件版本，最终依赖图不变。
- 本次没有发现可通过直接 import 搜索证明安全删除的其他直接依赖。MCP、Provider SDK、PyYAML、数据库和前端依赖均有运行时、测试或构建路径。

### 不应按“未直接调用”清理的模块

- `city_quest/mcp/server.py` 有独立的 `python -m city_quest.mcp.server` 入口，由 MCP SDK 启动，README 与 MCP 集成测试均验证该入口。它不是无调用者死代码。
- `city_quest/mcp/client.py` 在 Runtime 的显式启用路径中创建 Bridge，且由真实 stdio 协议集成测试使用。当前默认关闭不代表未使用。
- Skills 文件由 `SkillsLoader` 按文件系统加载，不会出现在常规 Python import 引用中。
- 数据库 ORM 模型由 metadata/Alembic 注册使用；Migration 是不可删除的历史升级链。
- `WorkflowSnapshot` 是刷新后展示状态的本地持久化实现，Node 测试覆盖其脱敏和恢复语义。

### 维护风险候选

- `agents/orchestrator.py` 约 1,042 行，包含 Loop 状态机、决策/动作执行、Critic、事件和序列化辅助。当前覆盖了多种必须保留的失败、取消和终止分支。此次不拆分，以避免低收益的大范围移动和 Loop 回归风险。
- `services/itineraries.py` 约 825 行，集中行程版本状态转换、约束和快照映射。它是版本语义边界，需以行为测试为前提再拆分。
- `agents/itinerary_modifications.py` 约 748 行、`agents/routes.py` 约 606 行，分别含自然语言修改和路线工作流编排；当前报告确认它们共用 `ItineraryService` 版本边界。没有发现可安全删除的独立重复状态机。
- `frontend/src/pages/ItineraryPage.tsx` 约 1,030 行，将 AI 规划、AI 修订、手动调整、候选对比、预算展示与确认交互放在同页。存在可维护性风险，但拆分会触及多个已完成流程。本次以精简阶段风险控制为由暂不拆分，记录为后续小步整理项。

以上行数用于定位审查重点，不作为删除代码的理由。

## 问题清单

| 优先级 | 文件/范围 | 问题与影响 | 建议 | 风险 |
| --- | --- | --- | --- | --- |
| P0 | 无 | 本次静态审计未确认会破坏核心业务、安全边界或数据库语义的问题。 | 无需因审计而引入行为改动。 | — |
| P1 | 依赖清单 | `httpx2` 没有源码级 import，但 Starlette TestClient 动态依赖并在移除后发出弃用警告。 | 保留依赖，避免测试客户端兼容退化。 | 无代码行为变化。 |
| P1 | `docs/ARCHITECTURE.md` | 文档前部仍把系统描述成目标架构，含尚未实现的 Outbox、SSE、认证契约、Guide/Knowledge、workers 等图示内容；与后部 Phase 3–6 实际实现并置，容易将计划能力误认为现状。 | 按现状重写架构概览和组件图，保留明确未实现边界与历史阶段信息。 | 低，仅文档。 |
| P2 | `docs/PROVIDER_CONFIGURATION.md` | Browser Map 表中仍写“最近验收中 SDK 加载成功但地图容器初始化失败”，与 Phase 1 后修复及 README、Phase 6 报告相矛盾。 | 改为引用真实 Provider 验收报告与 Phase 1 修复后的验证结果。 | 低，仅文档。 |
| P2 | `docs/AGENT_LOOP_AUDIT.md`、旧简化审计文档 | 日期为 2026-12-16 的只读基线仍在说明当前缺少真正 Agent Loop，与 Phase 2/3 的当前实现相矛盾。 | 保留原始历史审计不可改写，新增 Phase 7 报告明确当前代码和过时结论。 | 低，仅文档。 |
| P2 | `frontend/src/pages/ItineraryPage.tsx` | 单文件承担多个行程流程，理解和局部变更成本较高。 | 后续按明确 UI 职责拆成少量有意义子组件，并沿用现有页面状态/API。 | 中，触及候选、预算及编辑状态，当前阶段不做。 |
| P2 | `city_quest/agents/orchestrator.py`、`services/itineraries.py` | 复杂状态逻辑集中在较长模块，修改风险较高。 | 仅在独立边界清楚且可由现有行为测试覆盖时拆分；本阶段保留。 | 高，涉及 Loop 和版本状态机。 |
| P3 | 全项目 | 当前工作目录没有 `.git` 元数据，无法用 Git diff 精确报告是否存在用户既有未提交修改或自动生成的变更。 | 通过实际文件清单和前后统计报告本阶段工作；在有 Git 仓库的开发环境审阅变更。 | 中，变更归因限制。 |

## 验收基线和待执行验证

本次审计阶段实际完成 `uv run pytest --collect-only -q`，收集 **162 项**，没有执行测试。代码修改前基线统计已记录。Phase 7 实施结束时按同一口径重新统计，并执行全量 pytest、Node 快照测试、TypeScript 检查、前端生产构建、`compileall`、Alembic 检查与升级/健康检查。真实 Provider 是否在线通过以独立验收报告为准，不以 Mock 测试推定。

## 审计结论

当前主体架构已有清晰的确定性 Service、Repository、Provider、Registry 和受限 Agent Loop 边界。依赖实测没有可安全移除项。明显文档偏差集中在架构目标描述和 Browser Map 旧状态。未发现需要合并的第二套版本系统、Tool Registry、API Client 或预算计算。长文件确有维护风险，但缺少低风险、边界明确的结构变更依据，因此本阶段先保留这些文件及所有业务行为。
