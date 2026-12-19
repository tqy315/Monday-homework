# CITY QUEST Phase 5 报告

日期：2026-12-17

## 完成概况

Phase 5 在原有行程、Route Agent、有限 Super Agent Loop、Tool Registry、BudgetService 和 ItineraryVersion 机制上增加了 AI 对话式修改和手动编辑。两种编辑都会先生成新的候选版本。活动版本只在用户接受后切换。

新增 API：

- `POST /api/v1/itineraries/{itinerary_id}/revisions/ai`：自然语言修改。请求包含 `actor_id`、`expected_revision`、明确的 `base_version_number` 和 `instruction`。
- `POST /api/v1/itineraries/{itinerary_id}/revisions/manual`：提交完整的多日计划。请求包含 `actor_id`、`expected_revision`、`base_version_number` 和按日期排序的 `days`。

## AI 修改执行流程

`ItineraryRevisionWorkflow` 首先加载请求指定的活动版本或待确认候选版本，并检查版本号和 `state_revision`。若存在候选，用户必须明确以该候选版本为修改基准。当前活动版本与候选不会被合并。

现有 `SuperAgentOrchestrator` 运行最多 8 轮的有限 Loop。第一轮结构化输出包含 `ItineraryRevisionIntent`，记录修改类型、地点/日期、搜索需求、预算变化、保留地点、澄清问题和原始请求。若需澄清，流程返回问题且不创建候选。

Super Agent 可以调用 Discovery Agent 搜索新地点、调用 Route Agent 安排完整日程、调用 `calculate_trip_budget` Tool 重新计算，或根据 Critic findings 继续下一轮。完成时必须有最后一次路线后的预算计算。Loop 失败、超时、Provider 未配置或达到迭代上限都会返回实际终止状态且不创建候选。

Discovery 搜索复用 `search_travel_places` Registry Tool、Places Provider 和 `PlaceSearchService`。只有来自 Provider 的地点 ID 可供 Route Agent 使用。没有坐标或明显属于停车、车站、机场、加油站等交通设施的结果不会进入 Discovery Agent 的景点候选。新增地点保留原 Provider ID、坐标和来源，并记录用户选点。

Route Agent 只通过现有高德步行路线 Tool 获取路线。确定性 `RouteCritic` 检查每日相邻点的路线覆盖、Provider 度量和几何。E1 `ItineraryService` 检查保护规则、用户选点和版本并发。`WorkflowCriticAgent` 的 findings 会进入下一轮 Super Agent 决策上下文。

## 手动编辑执行流程

页面在选定的活动版本或待确认候选上编辑一个本地完整的按日草稿。支持已有 Place 添加到指定日期、删除未完成且未锁定地点、跨日移动、同日上移/下移、编辑日期主题、建议到达时间和停留时长。地点必须已经来自地点搜索或发现结果，不能只输入名字创建 Place。完成、进行中或锁定地点的相应操作被禁用，后端仍再次验证。

提交后，后端验证日期唯一且顺序正确、同一地点不重复、地点属于目的地城市、每日节奏符合限制，再使用共享 Route Agent 和 Routing Tool 重算路线，使用共享 Budget Tool 重新计算预算，并运行 RouteCritic 与 E1 约束检查。会话中的 discovered Place 必须携带 `exploration_id`，提交操作会显式将其标记为 selected 并记录行程用户选择。只在所有检查通过后创建候选。

## 候选版本、对比与并发

普通修改会创建一个基于活动版本的新候选。活动版本及其修订号对应的当前指针不被提前切换。用户在候选待确认时再次修改，需要把该候选版本号作为基准。系统基于候选内容生成新的独立候选，并把旧候选记为已拒绝/替代，同时写入现有用户确认记录和修订号。活动版本仍保持不变。

接受和拒绝使用 E1 现有 API。接受后新版本成为活动版本；拒绝后原活动版本继续有效。过期 `expected_revision` 返回 HTTP 409。候选摘要由后端基于两个版本计算，包括新增、删除、移动地点、日期变化、路线距离/时长和预算差额。候选的 `change_reason` 保留编辑来源与修改摘要。

用户明确要求删除已选但仍为 planned 且未锁定的地点时，修改输入会记录目标地点 ID，允许 E1 校验识别为显式用户移除。完成、进行中、锁定地点仍不能移除或移动。

## 路线与预算

修改后的路线使用原有 Route Agent、步行路线 Provider Tool 和 RouteCritic。其他交通方式继续显式保持无真实路线数据，不生成直线距离或伪造几何。预算由 Phase 4 的 `BudgetService` 经共享 `calculate_trip_budget` Tool 计算。只有候选计划中仍存在的 Place 关联费用会计入重新计算。费用中的 actual、estimated、unknown、分类和每日明细仍保留。

本阶段集成测试使用带 `is_mock=true` 的 LLM、Places 和 Routing 测试 Provider。它们验证请求编排、路线和预算闭环，不构成真实 Provider 在线验收。`calculate_trip_budget` 是本地确定性 Tool，调用记录中的 `is_mock=false` 表示其确实执行了预算服务。

## 前端

`ItineraryPage` 增加自然语言修改输入、Loop 真事件显示、终止状态、Critic findings、编辑基准说明、手动多日草稿编辑和后端候选差异展示。候选区域显示新增/删除/移动地点、日期变化、预算变化及执行结果，并保留现有接受/拒绝按钮。请求期间复用既有 loading/notice 行为。没有建立聊天记录或 Agent 历史数据库。

## 文件清单

### 新增

| 文件 | 作用 |
| --- | --- |
| `city_quest/domain/itinerary_modification.py` | AI 与手动修改请求 Schema |
| `city_quest/agents/itinerary_modifications.py` | AI Loop 和手动编辑编排，复用共享 Agent、Tools 与 E1 服务 |
| `tests/integration/test_itinerary_revisions.py` | Mock Provider 端到端修改流程、保护与候选机制测试 |
| `docs/PHASE_5_REPORT.md` | 本阶段报告 |

### 修改

- `city_quest/agents/schemas.py`、`city_quest/agents/orchestrator.py` 增加结构化修改意图和澄清终止。
- `city_quest/agents/routes.py`、`city_quest/services/itineraries.py`、`city_quest/domain/itinerary.py` 支持每日路线 Critic、明确的用户选点移除、选定源版本及新候选替换。
- `city_quest/services/budgeting.py` 在地点从候选中移除时排除与之关联的用户实际价格。
- `city_quest/runtime.py` 增加工作流构建入口。
- `city_quest/api/itineraries.py` 增加 AI 和手动修改接口。
- `city_quest/core/errors.py`、`city_quest/domain/itinerary.py` 将行程版本冲突和约束失败映射到稳定的 409/422 API 错误，并携带候选源版本和明确用户移除记录。
- `frontend/src/api/client.ts`、`frontend/src/api/types.ts`、`frontend/src/App.tsx`、`frontend/src/pages/ItineraryPage.tsx`、`frontend/src/styles.css` 增加 API、状态同步、编辑控件、Loop 记录和差异显示。
- `README.md`、`docs/ARCHITECTURE.md`、`docs/PROVIDER_CONFIGURATION.md` 更新 Phase 5 能力边界和 Provider 失败行为。

## 数据库变更

没有新增 Migration 或数据库表。修改来源写入现有 `ItineraryVersion.created_by`、`change_reason`、`planning_request`、`daily_plan`、`budget_summary` 和现有用户确认记录。版本修订继续使用 `state_revision`。

## 实际验证结果

| 检查 | 结果 |
| --- | --- |
| AI/手动修改、E1 行程、Route Workflow、Phase 3 规划定向回归 | 33 passed |
| Phase 5 修改与预算定向测试 | 14 passed，之后增加 Critic 重试、删除关联实际费用和 Loop 失败测试 |
| 全量 pytest（Phase 5 最终代码） | 159 passed，0 failed，用时 135.63 秒 |
| TypeScript 检查 | `npm run check` 通过 |
| 前端生产构建 | `npm run build` 通过，Vite 构建成功 |
| Python 编译 | `python -m compileall -q city_quest alembic tests` 通过 |
| Alembic | `alembic check` 报告 `No new upgrade operations detected.` |
| 后端启动与 API | Uvicorn 成功启动，`/health/ready` 返回 `ready`，OpenAPI 包含两个 revisions 路由 |

## 尚有限制

- AI 意图需要明确映射地点和目标日期。若模型不能确定修改关键条件，可返回澄清请求。
- 自动新增地点依赖可用的 Places Provider、符合类别筛选的 Provider 结果和坐标；搜索失败时不创建候选。
- 步行路线和预算估算范围沿用 E2/Phase 4 限制。无 Provider 数据不会由模型补造。
- 手动增加仅从已存在的城市 Place 列表或明确关联的 Discovery 结果选择，没有增加新的独立地点搜索屏幕。
- Loop Trace 只存在于本次同步响应，没有持久化服务端工作流历史。
- 测试验证是 Mock 集成和本地确定性计算，没有执行真实 LLM、地图或 GPS 请求。

## 阶段边界确认

本阶段没有增加用户注册/认证、Guide Agent、LLM Budget Agent、第二套 Orchestrator、嵌套 Loop、聊天历史数据库、天气、社交功能或新依赖。没有自动接受候选，没有修改旧项目，没有进入 Phase 6。
