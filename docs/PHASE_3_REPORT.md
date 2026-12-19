# CITY QUEST Phase 3 报告

日期：2026-12-16

## 1. 完成范围

- 新增 `POST /api/v1/itineraries/ai-plan`，接收目的地、日期、人数、预算/币种、预算档次、兴趣、节奏、交通偏好、必须地点、排除类型和特殊要求。
- 初始规划由共享 `SuperAgentOrchestrator` 驱动。它可以按状态选择 Discovery Agent、Route Agent、继续搜索、finish 或 fail。每轮之后继续调用 Workflow Critic，Critic findings 会进入下一轮决策上下文。
- Discovery Agent 使用共享 Tool Registry 的 `search_travel_places` 搜索配置的 Places Provider。响应经现有 PlaceService 归一化、去重并保留 Provider ID、坐标系和来源。Discovery Agent 只能返回 Provider 结果中的地点 ID。
- Route Agent 将已搜索且 Discovery Agent 选中的地点安排到每个旅行日，并只对同一天内相邻地点请求已注册的步行路线 Tool。建议到达时间和停留时长显式标记为建议。
- E1 的候选确认机制继续控制正式行程。AI 规划创建一个空的活动基线版本和完整的候选版本，候选被拒绝时活动版本不变，接受后才成为活动行程。
- 前端提供旅行需求表单、逐轮 Agent Trace、多日候选、每日地点详情链接、按日期切换地图、接受/拒绝和无可靠照片时的占位显示。

本阶段没有实现完整预算估算/控制、对话修改、Guide Agent、酒店预订、天气或服务端 Workflow 历史。没有自动接受候选方案。

## 2. 用户操作流程

1. 在行程页面填写目的地和日期，选择人数、预算、兴趣、节奏和交通方式，并填写可选的必须地点、排除类型及特殊要求。
2. 提交后，Super Agent 从用户选择的兴趣和必须地点构造有限搜索主题，并自主决定要搜索的主题。
3. Discovery Agent 经 Tool Registry 调用 Places Provider。Provider 地点被规范化保存，并以真实来源或 `is_mock=true` 返回 Loop。
4. Super Agent 读取候选地点及 Critic findings，决定是否继续搜索或安排行程。
5. Route Agent 校验所有地点来自搜索结果、符合必须地点和排除约束、日期完整、每日地点数量符合节奏，并按顺序编排日期和建议时间。
6. 步行偏好下，Route Agent 经共享步行路线 Tool 查询真实路线距离、耗时及几何。公共交通、驾车和混合交通目前标记为暂不支持真实路线计算，不返回伪造距离或路线。
7. Super Agent finish 并通过 Critic 后，服务使用 E1 版本系统创建候选版本。页面按天展示地点、路线数据和预算输入状态。
8. 用户接受后候选才切换为当前版本。用户拒绝后当前版本保留。

## 3. Loop 实际运行证据

### Mock 端到端流程

`tests/integration/test_ai_trip_planning.py` 使用 `phase_3_explicit_mock_llm`、`phase_3_explicit_mock_places` 和 `phase_3_explicit_mock_routing`。三者均明确设置 `is_mock=true`。

1. 第 1 轮 Super Agent 选择 Discovery Agent 搜索用户兴趣与必须地点。
2. Discovery Agent 通过 `search_travel_places` Tool 执行两次 Mock POI 搜索，只返回这些结果中的地点。
3. 第 1 次 Workflow Critic 返回 finding，要求再搜索一个用户选择的兴趣。
4. 第 2 轮 Super Agent 读取该 finding 后再次选择 Discovery Agent，搜索 `interest_1`。集成测试断言下一次结构化决策确实包含上一轮 Critic finding，并且第 2 轮发生新的 Discovery Agent 调用。
5. 第 2 次 Critic 接受地点证据。Super Agent 随后选择 Route Agent，将三个 Mock 地点安排到两天，并通过 Registry 请求一段同日 Mock 步行路线。
6. Critic 审核 Route Agent 输出。下一轮 Super Agent 自主选择 finish，Critic 再审核最终结果。
7. 测试验证了两天候选、Provider 路线段、Mock provenance、接受后激活、拒绝后活动空基线保持不变，以及公共交通偏好不生成路线段。

这是 Loop 行为验证，不能作为真实服务结果。

### 真实 Provider 调用

- 高德 POI：真实请求 `长沙 博物馆`，Adapter 返回 5 条结果，`provider=amap_web_service`、`is_mock=false`。湖南省博物馆 Provider ID 为 `B02DB00018`，地址为东风路 50 号，坐标为 GCJ-02 `(112.993499, 28.211876)`。长沙简牍博物馆 Provider ID 为 `B02DB030GI`，地址为白沙路 92 号，坐标为 GCJ-02 `(112.983130, 28.184854)`。长沙博物馆 Provider ID 为 `B0FFFH94ZB`，坐标为 GCJ-02 `(112.980748, 28.241940)`。这些记录标为 `partially_verified`。同一搜索还返回一个博物馆停车点，显示结果需要结合类型和用户意图筛选。
- 高德步行路线：真实请求从本次 POI 结果中的湖南省博物馆到长沙简牍博物馆，返回 `route_status=available`、`distance_m=3884`、`duration_s=3107`、139 个几何点、15 个分段，`is_mock=false`。
- OpenAI-compatible LLM：配置状态检查只输出变量配置状态，Provider 与 API Key 均显示已配置。对真实结构化输出执行一次限制为 8 秒、0 重试的请求，返回 `provider_timeout`、HTTP 504、1 次尝试，安全错误信息为 `The LLM provider request timed out.`。一次真实端到端规划也在第一个 Super Agent 决策处以 `provider_error` 终止，没有触发 POI 搜索或创建候选。因此真实 LLM 端到端流程尚未通过验收。

端到端调用后将 LLM `provider_timeout` 明确映射为 Loop `timed_out`。随后自动化测试覆盖了该终止状态；由于真实 Provider 请求已经超时，本阶段没有再次消耗真实模型调用额度。

报告没有输出任何密钥或完整环境变量值。真实 POI/路线调用与 Mock 端到端测试分别记录。

## 4. 数据库变化

新增 Alembic Migration `20261216_0008`，不修改历史 Migration。

- `itinerary_versions.planning_request` 保存结构化旅行要求，包括预算输入和特殊要求。
- `itinerary_versions.daily_plan` 保存每一天的日期、主题、概述、地点顺序、建议时间、路线支持状态及说明。
- `itinerary_stops.selection_source` 增加 `agent`，区分 AI 根据一次明确旅行规划请求生成的候选地点与用户原始选点和周边 Discovery 选点。
- 行程 `travel_mode` 约束增加 `mixed`。

迁移在隔离 SQLite 测试库中执行，现有项目运行数据库未被此检查命令迁移。`alembic check` 在隔离数据库升级至 head 后报告无额外差异。

## 5. 文件清单

- `city_quest/domain/trip_planning.py` 定义旅行输入和每日安排结构。
- `city_quest/domain/itinerary.py` 增加 AI 来源和多日计划的读写合同。
- `city_quest/db/models/itinerary.py` 保存规划请求和每日计划，并扩展候选地点来源约束。
- `city_quest/services/itineraries.py` 在 E1 版本服务中创建 AI 候选，保持活动版本不变，并在后续状态版本中保留多日数据。
- `city_quest/services/place_search.py` 把 Provider 搜索结果归一化逻辑提取为可复用的响应持久化方法。
- `city_quest/agents/trip_planning.py` 组合共享 Loop、Discovery Agent、Registry POI Tool、Route Agent、确定性约束校验和 E1 候选提交。
- `city_quest/agents/routes.py` 增加逐日地点和时间校验，以及只计算每日内部步行路线的 Route Agent 方法。
- `city_quest/agents/orchestrator.py` 将 LLM Provider 的结构化请求超时映射到 Loop `timed_out` 状态。
- `city_quest/agents/schemas.py` 增加 Critic 规划审查指引。
- `city_quest/api/itineraries.py` 增加 AI 规划 REST 入口。
- `city_quest/runtime.py` 绑定已有 Provider、Registry、Skills 与 Loop。
- `alembic/versions/20261216_0008_multi_day_ai_plans.py` 新增多日规划数据迁移。
- `frontend/src/api/types.ts`、`frontend/src/api/client.ts` 增加旅行请求、多日计划和 AI API 类型。
- `frontend/src/pages/ItineraryPage.tsx` 增加规划表单、Trace 失败反馈、多日候选与日期地图筛选。
- `frontend/src/styles.css` 增加规划表单、多日卡片、地图筛选和地点占位图样式。
- `tests/integration/test_ai_trip_planning.py` 验证 Critic findings 改变下一轮、候选版本接受/拒绝、真实 Route Provider 与 Mock 边界、非步行无假路线和空搜索不建行程。
- `tests/unit/test_agent_workflow.py` 增加 Provider timeout 终止状态验证，`tests/integration/test_migrations.py` 核实新数据库版本和新增 JSON 列。
- `README.md`、`docs/ARCHITECTURE.md`、`docs/PROVIDER_CONFIGURATION.md` 更新为当前 Phase 3 实现。
- `docs/AGENT_LOOP_AUDIT.md` 和 `docs/PRODUCT_GAP_AUDIT.md` 保留原审计内容，并标明其 Phase 3 前的审计基线。

## 6. 测试与工程验收

- Phase 3 聚焦用例：13 passed。
- 全量 pytest：141 passed。
- TypeScript 检查：`npm run check` 通过。
- 前端生产构建：`npm run build` 通过，Vite 成功生成资源。
- Python 编译：`python -m compileall -q city_quest alembic` 通过。
- Alembic：隔离 SQLite 数据库升级到 `20261216_0008` 后，`alembic check` 通过并报告 `No new upgrade operations detected.`。
- 项目数据库 `data/city_quest.sqlite3` 原先处于 `20261216_0007`，且 Trip/Version/Stop 都为空。应用 `20261216_0008` 后数据库达到新 head，健康检查 `GET /health/ready` 返回 HTTP 200、`status=ready`、`database=ready`。
- 真实高德搜索和路线分别完成一次低请求量验证。真实 OpenAI-compatible structured-output 请求超时，真实 Loop 未生成行程候选。自动化多日端到端流程使用明确 Mock。

## 7. 遗留事项

- 真实 OpenAI-compatible 调用在当前环境超时，无法验证真实 LLM 对搜索结果和 Critic findings 的端到端响应。自动化 Mock Loop 已覆盖该执行机制。
- 当前 POI Provider 不提供可验证的地点照片、可靠开放时间或价格字段。界面使用占位照片，时间为建议值，费用保持未知。
- 预算当前只作为输入和规划约束保存，不汇总费用、不做准确预算控制。
- 公共交通、驾车、混合交通没有真实路线 Provider。
- 规划工作流在同步 HTTP 请求内执行，没有后台任务或持久化历史。

## 8. 阶段边界

本阶段只做初始 AI 多日规划。没有实现完整预算引擎、对话式修改、Guide Agent、酒店预订、天气或服务端 Workflow 历史，没有自动接受候选方案，没有开始 Phase 4。
