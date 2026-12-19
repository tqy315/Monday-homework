# CITY QUEST 旅行费用预算功能移除报告

## 实施结果

旅行费用预算已经从当前旅行规划、行程修改和前端展示流程中移除。用户仍可提供目的地、日期、人数、兴趣、节奏、交通偏好、必去地点、排除类型和特殊要求。

本次保留了 AMap 每分钟/每日调用配额、Provider 重试限制、Super Agent 提示上下文长度限制，以及行程领域中的 `time_budget_min`。这些字段控制外部请求或行程时间安排，不计算旅行费用。

## 删除与修改内容

删除了只服务旅行费用预算的领域模型、服务、Tool 和单元测试。

- `city_quest/domain/budget.py`
- `city_quest/services/budgeting.py`
- `city_quest/tools/budget.py`
- `tests/unit/test_budgeting.py`

更新了规划请求、Agent 决策、Runtime、初始规划和行程修改代码。预算输入、预算工具调用、预算重评估接口、预算摘要/差异 Schema、每日和分类费用统计、超支检查及相关前端 API 类型均已移除。`ItineraryPage` 的预算输入和结果展示已清除，表单布局随字段移除调整。

受影响的主要文件如下。

- 后端 `city_quest/domain/trip_planning.py`、`city_quest/domain/itinerary.py`、`city_quest/agents/schemas.py`、`city_quest/agents/orchestrator.py`
- 后端 `city_quest/agents/trip_planning.py`、`city_quest/agents/itinerary_modifications.py`、`city_quest/runtime.py`
- 后端 `city_quest/api/itineraries.py`、`city_quest/services/itineraries.py`、`city_quest/db/models/itinerary.py`
- 前端 `frontend/src/pages/ItineraryPage.tsx`、`frontend/src/api/types.ts`、`frontend/src/api/client.ts`
- 前端 `frontend/src/state/workflowSnapshot.ts`、`frontend/src/styles.css`
- 测试 `tests/integration/test_ai_trip_planning.py`、`tests/integration/test_itineraries.py`、`tests/integration/test_itinerary_revisions.py`、`tests/frontend/workflowSnapshot.test.mjs`
- 文档 `README.md`、`docs/ARCHITECTURE.md`、`docs/PROVIDER_CONFIGURATION.md`、`docs/CODE_WALKTHROUGH.md`、`docs/DEFENSE_GUIDE.md`

## Agent Loop 与 Critic

Super Agent 仍然在每轮请求新的结构化决策，执行获准的 Discovery Agent、Route Agent 或 Tool，将执行结果交给 WorkflowCriticAgent 审查，并把 Critic findings 带入后续决策。继续、完成、失败、超时、取消和最大迭代等结束处理保留，硬性最大迭代次数仍为 8。

规划不再要求生成预算任务、调用费用 Tool、检查每日费用、按预算删改地点、生成费用摘要或审核超支。WorkflowCriticAgent 不再收到费用审核指令。地点 Provider 证据、用户目的地和日期、必去地点、排除要求、路线 Provider 结果及行程结构约束仍由现有确定性校验和 Critic 流程检查。

## API 和数据库兼容

`POST /api/v1/itineraries/{itinerary_id}/budget/reassess` 已移除。Trip Planning Request 不再接受费用预算字段。旧请求中的费用字段会在读取和基于历史行程构建新请求时过滤。

没有新增 Alembic Migration。数据库中历史 `itinerary_versions.budget_summary` 列保留，ORM 以 `legacy_budget_summary` 属性映射同一列。历史记录不会被清除，当前 Itinerary Snapshot 不暴露该字段。迁移 head 保持 `20261216_0009`，Alembic 未检测到 schema 差异。

## 验证结果

- 全量 pytest 通过，153 passed，0 failed，耗时 137.62 秒。
- 前端 Workflow Snapshot Node 测试通过，2 passed，0 failed。
- TypeScript 检查通过，命令为 `npm run check`。
- 前端生产构建通过，命令为 `npm run build`。
- Python 编译通过，命令为 `uv run python -m compileall -q city_quest alembic tests`。
- Alembic 当前版本和唯一 head 均为 `20261216_0009`。
- `uv run alembic check` 通过，输出 `No new upgrade operations detected.`
- 初始规划集成测试覆盖费用字段不在响应中、旧预算输入被拒绝以及 Loop 工具记录不含预算 Tool。
- 历史行程兼容测试确认旧 JSON 和 `budget_summary` 数据仍保存在数据库，当前 Snapshot 不返回费用摘要。

本次没有执行真实 LLM、AMap 或其他外部服务调用。专项和全量业务测试使用项目测试环境及显式 Mock，不构成真实 Provider 验收。

## 残留依赖核对

当前运行时代码中没有 BudgetService、旅行预算 Tool、费用计算 API 或规划费用状态。剩余费用相关字段只用于历史数据兼容与对应测试。旧 Phase 报告仍记录其编写时的历史实现，未改写历史报告。

代码中仍出现的 provider call budget、retry budget 和 prompt budget 表示请求配额、重试上限和上下文长度，与旅行费用无关。E1 的 `time_budget_min` 表示行程时间约束，也继续保留。

AI 规划超时未在本阶段调整。
