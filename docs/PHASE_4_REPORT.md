# CITY QUEST Phase 4 报告

日期：2026-12-17

## 预算系统架构

`BudgetService` 使用 `Decimal` 确定性计算用户提供价格、规划估算和未知费用。费用项目带有稳定 ID、分类、币种、数量、按人或按团体范围、日期和来源。重复 ID 会被拒绝或由真实用户价格替代同 ID 估算，未知价格保持 `amount=null`。

`calculate_trip_budget` 是共享 Tool Registry 中的本地确定性 Tool，要求 `budget:calculate` 权限。它调用 Budget Service 并返回预算汇总、每日与分类明细、未知项目、可调整地点和调整建议。该 Tool 的 `is_mock=false` 表示它真实执行了本地预算计算。POI、路线和测试 LLM 可以独立标记为 Mock。

AI 多日规划由已有有限 Super Agent Loop 协调 Discovery Agent、Route Agent、预算 Tool 和 Workflow Critic。每次 Route Agent 规划后，Loop 必须再运行预算 Tool。确定性结束条件会阻止在最新路线没有预算检查或最新预算仍超出时结束。只有 Budget Service 标记为可移除的可选地点可以被移除。必去地点保护由服务代码执行。Loop 保持最多 8 轮硬上限，不创建预算专用嵌套 Loop。

`ItineraryVersion.budget_summary` 保存与对应日程匹配的预算摘要。预算重评估使用用户提交的 Decimal 金额重新计算，并创建新候选版本。原活动版本保持不变，候选仍须经现有接受或拒绝流程处理。

## 预算计算示例

以下为实际运行 `BudgetService` 的结构化测试样例，地点和金额均为测试夹具，不代表真实景点报价。人数为 2，预算为 500 CNY，包含景点、餐饮和住宿。

| 项目 | 结果 |
| --- | --- |
| 用户提供的门票单价 | 55 CNY/人，来源 `user_provided`，合计 110 CNY |
| 景点规划估算 | Museum B 40 CNY/人、Park A 20 CNY/人，合计 120 CNY |
| 餐饮规划估算 | 90 CNY/人日，两日两人，合计 360 CNY |
| 住宿 | 1 项未知，金额为 `null` |
| 已知价格合计 | 110 CNY |
| 估算费用合计 | 480 CNY |
| 已计价费用 | 590 CNY |
| 第一天费用 | 370 CNY，另有 1 项住宿未知 |
| 第二天费用 | 220 CNY |
| 预算剩余 | -90 CNY |
| 状态 | `over_budget`，同时明确显示存在未知费用 |

该样例由确定性服务执行。测试地点是 Mock 输入，用户价格仅用于验证 `actual` 字段和来源流程，未作为真实市场价格验证。

估算规则版本为 `changsha-planning-estimates-1.0`，当前只针对长沙 CNY 规划参考值。高德 POI 不提供本系统可验证的门票、餐饮、住宿或公共交通实际价格。没有适用规则或可信来源的费用保持未知，不执行汇率换算。

## 超预算调整示例

多日规划集成测试使用明确标记的 Mock LLM、Places Provider 和步行路线 Provider。预算 450 CNY 时，初始预算检查为 590 CNY 并返回 `over_budget`。Budget Tool 标出两个可选地点，Route Agent 重新规划时保留用户必去地点，只移除这两个可选地点。调整后第二次预算检查为 440 CNY，状态为 `near_budget`。候选只在两次计算和 Critic 完成后创建，并仍等待用户确认。

该流程没有请求真实地图服务或真实 LLM。路线和地点是 Mock；金额来自本地固定估算规则。测试还验证必去地点仍存在、预算工具在路线调整后再次执行，以及失败或拒绝候选不会切换活动版本。

## 候选版本与 API

- `POST /api/v1/itineraries/ai-plan` 返回附带 `budget_summary` 的多日候选版本。
- `GET /api/v1/itineraries/{id}` 和历史接口读取候选或活动版本各自的预算摘要。
- `POST /api/v1/itineraries/{id}/budget/reassess` 接受 `actor_id`、`expected_revision` 和新的 Decimal 预算金额。它将旧候选标记为已拒绝并创建新的候选版本，递增现有修订号。
- `POST /api/v1/itineraries/{id}/accept` 接受后，预算摘要随新活动版本返回。
- `POST /api/v1/itineraries/{id}/reject` 拒绝候选时保留原活动版本和原预算。

迁移新增 `itinerary_versions.budget_summary` JSON nullable 列。它存放结构化预算摘要，早期版本可以保持空值。该字段随版本读取，不需要独立索引。迁移 `20261216_0009` 从 `20261216_0008` 升级，没有修改旧项目数据库或历史迁移。

## 前端预算区域

行程候选及活动版本显示预算金额、已计价费用、每人金额、剩余金额、使用比例、状态文字、分类汇总、每日费用、未知价格数量、价格来源和估算限制。费用明细区分真实价格、规划估算和未知。超预算时显示超额和预算服务提供的调整建议。

用户可以在待确认候选中填写新预算金额并请求重新评估。页面收到新候选版本后仍等待用户明确接受或拒绝。预算编辑不覆盖活动版本。

## 文件清单

### 新增的预算模块

| 文件 | 用途 |
| --- | --- |
| `city_quest/domain/budget.py` | 预算项目、价格类型、范围、每日/分类汇总及输入输出 Schema |
| `city_quest/services/budgeting.py` | Decimal 汇总、去重、估算规则、未知费用和预算状态 |
| `city_quest/tools/budget.py` | 将预算服务封装成有权限约束的 Registry Tool |
| `alembic/versions/20261216_0009_budget_summary.py` | 为行程版本添加预算摘要字段 |
| `tests/unit/test_budgeting.py` | 预算计算与来源分类测试 |

### 修改文件

- `city_quest/db/models/itinerary.py`、`city_quest/domain/itinerary.py` 和 `city_quest/services/itineraries.py` 保存并映射版本预算摘要，创建重新评估候选。
- `city_quest/api/itineraries.py` 增加候选预算重评估接口，输入使用 Decimal。
- `city_quest/runtime.py`、`city_quest/agents/trip_planning.py` 和 `city_quest/agents/orchestrator.py` 接入 Budget Tool、路线后重新核算和预算完成门槛。
- `city_quest/core/config.py`、`.env.example` 和 `docs/PROVIDER_CONFIGURATION.md` 将有限 Loop 默认配置设为 8 轮，与原有硬上限一致。
- `tests/integration/test_ai_trip_planning.py`、`tests/integration/test_migrations.py` 覆盖超预算重排、预算复算、候选接受/拒绝及迁移结构。
- `frontend/src/api/client.ts`、`frontend/src/api/types.ts`、`frontend/src/pages/ItineraryPage.tsx` 和 `frontend/src/styles.css` 增加预算 API、类型、摘要显示和候选重评估交互。
- `README.md`、`docs/ARCHITECTURE.md` 和 `docs/PROVIDER_CONFIGURATION.md` 更新为 Phase 4 的实际能力和价格数据边界。
- `docs/PHASE_4_REPORT.md` 为本报告。

## 验证结果

| 验证项 | 实际结果 |
| --- | --- |
| 专项预算、AI 规划、迁移测试 | 16 passed |
| 全量 pytest | 151 passed，0 failed，用时 117.92 秒 |
| TypeScript 检查 | `npm run check` 通过 |
| 前端生产构建 | `npm run build` 通过，Vite 生成生产资源 |
| Python 编译 | `python -m compileall -q city_quest alembic tests` 通过 |
| Migration | 独立临时 SQLite 数据库从 `20261216_0008` 升级到 `20261216_0009`，检测到 `itinerary_versions.budget_summary` |
| Alembic check | `No new upgrade operations detected.` |
| HTTP 健康检查 | 独立 Uvicorn 服务返回 `status=ready`、`database=ready` |
| 预算 API 联调 | AI 候选生成、候选重新评估、接受和拒绝由 TestClient 集成测试执行通过 |

测试数据库和启动检查数据库均位于临时目录。项目默认数据库未用于迁移验证。当前执行目录没有 `.git` 元数据，因此无法生成 Git diff 或核验 Git 变更状态。报告文件清单按实际新增和修改的代码整理。

## 尚未实现和估算限制

- 没有已接入的门票、餐饮、住宿、公共交通或城际交通价格 Provider。
- 估算规则只有长沙 CNY 规划参考值，不是商家报价，也不保证与出行日期一致。
- 其他币种不转换。未知费用不计入已计价合计，但会在项目明细中保留并使状态为数据不足，除非已计价费用本身已经超预算。
- Budget Tool 的本地计算是真实确定性代码执行。此次闭环集成使用 Mock LLM、地点和路线，不是线上 Provider 验收。
- 本阶段没有实现对话式修改、用户认证、服务端 Workflow 历史或自动接受候选。

## 阶段边界

本阶段没有新增 LLM Budget Agent，没有让 LLM 生成价格，没有实现对话式行程修改，没有建立服务端 Workflow 历史，没有自动接受候选，也没有进入 Phase 5。
