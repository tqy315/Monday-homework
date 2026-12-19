# CITY QUEST Phase 7 报告

日期：2026-12-17

## 审计和变更范围

先完成 [Phase 7 审计报告](PHASE_7_AUDIT.md)，再按审计证据校正文档。审计发现多数历史审计材料的基线早于 Phase 2–6，当前代码已经有有限 Super Agent Loop、旅行规划、预算、行程修改、GPS/Demo、轨迹和到达能力。本阶段没有把旧审计结论直接套用到当前代码。

实际文件变化如下。

| 文件 | 变化 | 原因 |
| --- | --- | --- |
| `docs/PHASE_7_AUDIT.md` | 新增 | 记录当前规模、模块调用边界、风险和精简依据。 |
| `docs/PHASE_7_REPORT.md` | 新增 | 记录实施与验证结果。 |
| `docs/ARCHITECTURE.md` | 修改 | 将文档标题、目录、组件图和边界描述更新为当前实现，标明未实现的 Outbox、SSE、Worker、认证和知识检索等能力。 |
| `docs/PROVIDER_CONFIGURATION.md` | 修改 | 移除地图容器修复前的旧验收描述，引用 Phase 1 修复后的真实环境验收记录。 |

没有删除应用/测试文件，没有新增或修改应用代码、前端代码、数据库模型、Migration、环境变量、密钥或旧项目文件。没有数据库行为变化。

## 精简与架构审查结论

- **重复职责：** 未发现第二套预算计算、候选版本持久化、Tool Registry、后端配置入口、API Client 或 API 错误安装机制。行程候选生成分别服务于 AI 规划、自然语言修改、手动修改、地点加入和到达后的路线更新，但都通过同一 `ItineraryService` 版本边界持久化与确认，因此保留各入口。
- **相似但不同的实现：** `DiscoveryService` 提供确定性移动发现；`DiscoveryWorkflow` 将 Discovery Agent、Tool Registry 和同一服务接入显式 Agent 流程。`RoutePlanningService` 负责确定性候选顺序，AMap Routing Adapter 解析步行路线，Agent Workflow 协调产品请求。它们不能合并成一个职责不清的“路线/发现服务”。
- **MCP：** 保留真实 SDK 客户端和独立 Server 启动入口。Server 通过 `python -m city_quest.mcp.server` 运行，Client 会发现远端工具并将其注册到同一权限边界；应用默认关闭 MCP 是显式配置行为。
- **Skills：** 保留文件系统加载器和 Markdown 文件。它们由运行时动态加载，不通过普通 Python import 引用。
- **依赖：** 曾尝试移除没有直接源码 import 的 `httpx2`，全量测试显示 Starlette TestClient 发出兼容弃用警告并明确建议安装该依赖。已恢复 `pyproject.toml` 和 `uv.lock` 中的原配置。最终依赖变更为零。
- **长文件：** Loop、行程状态机、修订工作流和行程页面都较长，但分别承载有限状态循环、版本不变量、自然语言修改流程和多个用户确认流程。没有足够低风险的边界证明可以在本阶段拆分，故保留。

没有代码行数导向的删除或格式化变更。

## Agent 架构和 Loop 保留情况

AI 多日规划、预算重评估和对话修改通过共享 `SuperAgentOrchestrator`。每轮重新请求结构化决策，按授权执行一个 Tool 或子 Agent，将执行证据交给 Critic，并将 Critic findings 放回后续决策上下文。Loop 具有最大迭代数、总执行时间、取消、重复动作防护、失败/超时记录和显式终止状态。该流程在 Phase 3/5 报告及当前 `tests/unit/test_agent_workflow.py`、`tests/integration/test_ai_trip_planning.py`、`tests/integration/test_itinerary_revisions.py` 中有行为覆盖。

Discovery Agent 使用 Registry Tool 获取 POI 搜索候选。Route Agent 使用现有步行路线 Tool 和确定性规划逻辑。确定性 Route Critic 检查路线与行程约束。`WorkflowCriticAgent` 是 Loop 中对执行证据的模型审查，二者职责不同。MCP Tool 保持 `origin=mcp`，本地 Python Tool 不伪装成 MCP Tool。Super Agent Loop、BudgetService、MCP、Skills、版本确认和主要 Agent 均未删除或弱化。

## 前端整理情况

前端源码未改动。检查确认 `App.tsx` 持有跨页探索、行程、发现、轨迹和工作流状态；`api/client.ts` 集中封装 HTTP 和统一错误；`api/types.ts` 为共享 API 类型；`workflowSnapshot.ts` 只保存脱敏的最新展示快照，恢复时读取服务端行程状态且不会重新执行 Agent。`AmapView.tsx` 负责地图 SDK 生命周期与地图图层。

`ItineraryPage.tsx` 是约 1,030 行的维护风险点，包含规划、候选确认、手动编辑、预算和差异展示。本次没有拆分，以避免在同一变更中影响多个已验收的页面状态流程。Workflow Snapshot 恢复测试实际通过。

## 代码规模对比

统计口径与审计报告相同，忽略依赖、缓存、构建产物和生成文件。

| 范围 | 审计前 | Phase 7 后 | 变化 |
| --- | ---: | ---: | ---: |
| Python 应用 | 93 文件 / 11,387 行 | 93 文件 / 11,387 行 | 0 |
| Python 测试与共享配置 | 26 文件 / 4,908 行 | 26 文件 / 4,908 行 | 0 |
| 前端 `.ts`/`.tsx`/`.css` | 18 文件 / 6,349 行 | 18 文件 / 6,349 行 | 0 |
| Alembic Migration | 9 | 9 | 0 |
| Python pytest 用例 | 162 | 162 | 0 |
| Python/前端依赖 | 原清单 | 原清单 | 0 |

代码规模不变是有意结果。审计没有找到安全删除的重复业务实现；文档准确性修复与必要的架构边界更新解决了本阶段确认的问题。当前目录缺少 `.git` 元数据，无法提供 Git diff 或原有未提交状态，文件清单以本次实际执行的编辑为准。

## 验证结果

| 检查 | 实际结果 |
| --- | --- |
| 完整 pytest | **162 passed，0 failed**，199.88 秒。最终运行无弃用警告。此前临时移除 `httpx2` 时观察到 Starlette TestClient 兼容弃用警告，因此恢复了依赖。 |
| 前端 TypeScript | `npm run check` 通过。 |
| 前端生产构建 | `npm run build` 通过，Vite 构建成功。 |
| 前端工作流快照 | Node 测试 2 passed，0 failed。 |
| Python 编译 | `uv run python -m compileall -q city_quest alembic tests` 通过。 |
| Migration 升级 | 使用系统临时目录的新 SQLite 数据库，从 `0001` 逐条升级至 `20261216_0009`，成功。未更改项目现有数据库。 |
| Alembic check | 对上述升级后的临时数据库执行，结果 `No new upgrade operations detected.` |
| HTTP/API 检查 | Uvicorn 在临时迁移数据库上真实启动；`GET /health/ready` 返回 HTTP 200、`status=ready`、`database=ready`；`GET /openapi.json` 返回 HTTP 200，包含 31 个 API 路径及 `/api/v1/itineraries/ai-plan`。 |
| 核心业务回归 | AI 多日规划、Agent 每轮决策与 Critic feedback、发现/路线工具、预算、对话和手动行程候选、接受/拒绝/撤销、GPS/Demo、到达及轨迹清空均包含在全量通过的测试集中。 |

使用项目根 `.env` 运行 `alembic current` 显示本地数据库停在 `20261216_0008`，而迁移 head 是 `20261216_0009`。直接对该数据库运行 `alembic check` 因数据库未到 head 而拒绝检查。本阶段按“不改动现有数据库”边界保留此状态，改在隔离临时 SQLite 数据库完整验证迁移和 Alembic check。运行时健康检查使用已迁移临时数据库并返回 ready。

真实 LLM、AMap Web Service 与 GPS 的端到端状态仍以 `docs/REAL_PROVIDER_ACCEPTANCE_REPORT.md` 和阶段报告为准。本阶段未执行额外真实外部服务调用；Mock 测试不被描述为线上验收。

## 未解决事项

- `ItineraryPage.tsx`、`agents/orchestrator.py`、`services/itineraries.py` 等模块偏长，需在后续独立变更中建立明确组件边界并以回归测试保护。
- 当前项目本地 SQLite 库缺少 `20261216_0009`。需要在允许更新本地数据库时执行 `uv run alembic upgrade head`。
- 真实 LLM 的端到端稳定性、地图 Provider 的持续可用性以及 GPS 真实设备行为受运行环境影响。当前报告只引用已有真实验收记录。
- 真实景点照片 Provider 尚未接入，地点卡片保留占位显示。
- MCP 默认未接到产品 HTTP 请求，Knowledge Retrieval/Guide、服务端工作流历史、SSE、Outbox、后台 Worker 和认证均未实现。

## Phase 8 答辩入口

建议按以下顺序讲解代码。

1. `city_quest/main.py` 与 `city_quest/runtime.py` 展示 FastAPI composition、Provider 和 Agent Runtime 组装。
2. `city_quest/agents/orchestrator.py` 展示有限 Agent Loop、逐轮决策、执行证据、Critic feedback 和终止条件。
3. `city_quest/tools/registry.py` 与 `city_quest/mcp/client.py` 展示 Schema、权限、执行记录和 MCP 协议边界。
4. `city_quest/agents/trip_planning.py`、`itinerary_modifications.py`、`routes.py` 展示初始规划、对话修订和路线工作流如何调用共享服务。
5. `city_quest/services/itineraries.py` 和 `budgeting.py` 展示确定性业务规则、版本保护及预算计算。
6. `city_quest/services/explorations.py`、`exploration_tracking.py`、`arrivals.py`、`trails.py` 展示正常/Demo 位置、轨迹、Discovery 触发和到达处理。
7. `city_quest/providers/places/amap.py`、`providers/routing/amap.py`、`providers/llm/openai_adapter.py` 展示供应商 Adapter、错误边界和 Mock/真实来源区分。
8. `frontend/src/App.tsx`、`api/client.ts`、`map/AmapView.tsx`、`pages/ItineraryPage.tsx` 和 `state/workflowSnapshot.ts` 展示前端 API、地图、候选行程及快照恢复。
9. `alembic/versions/` 与 `tests/integration/` 展示数据库演进和主要端到端行为验证。

Phase 7 已完成。等待人工审核，不开始 Phase 8。
