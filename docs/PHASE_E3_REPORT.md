# Phase E3 动态行程重规划完成报告

## 范围

本阶段实现初始行程路线生成和新增景点后的候选重规划，复用 E1 的不可变版本、确认和并发控制，复用 E2 的 V3 步行 Routing Provider 契约、Phase C Tool Registry 和 Skills Loader、Phase D Place 数据。没有修改旧 Decision Time Machine，没有开发前端、GPS、轨迹、Geofence、Arrival、Guide、新 Agent Runtime 基础设施或 V5 适配，也没有新增数据库 Migration。

## 新增和修改文件

新增：

- `city_quest/agents/routes.py`：`RouteAgent`、`RouteCritic`、`ItinerarySuperAgent` 工作流，及经 Tool Registry 执行路线 Provider 的输入输出 Schema。
- `city_quest/services/route_planning.py`：确定性初始路线规划与候选景点插入策略。
- `city_quest/skills/route_agent.md`：路线 Agent 的版本化 Markdown 约束。
- `tests/integration/test_route_workflow.py`：端到端工作流测试，所有路线均由显式 Mock Provider 返回且 `is_mock=true`。
- `docs/PHASE_E3_REPORT.md`：本报告。

修改：

- `city_quest/domain/itinerary.py`：新增路线段输入/读取合同、差异摘要、初始行程输入及工作流结果合同。
- `city_quest/repositories/itineraries.py`：按顺序读取版本内的 RouteSegment。
- `city_quest/services/itineraries.py`：支持初始/候选版本写入 Provider 路线段，提供不写库的候选预校验，保护行程创建后已加入当前行程的用户选点，并在状态变更/撤销产生的新版本时复制对应路线段。未进入当前行程的已拒绝选点不会成为未来版本必须保留的景点。
- `city_quest/runtime.py`：增加 `build_itinerary_workflow(session)`，注入当前 Routing Provider、共享 Tool Registry 和 Skills Loader。
- `docs/ARCHITECTURE.md`：补充 E3 调用关系、数据责任和版本行为。

ORM 与 Migration 未修改。E1 的 `RouteSegment`、`ItineraryVersion` 和确认记录可承载本阶段数据。

## Agent Workflow 与工具调用

1. `ItinerarySuperAgent` 校验用户输入和 `expected_revision`，记录新增景点的明确用户选择。
2. `RouteAgent` 加载 `route_agent` Skill，要求已选景点坐标存在，通过 `calculate_walking_route` Tool Registry 条目调用 Routing Provider。Tool Registry 执行参数/输出校验、`routing:walking` 权限检查、超时控制，并记录 request/task/correlation ID 与 Mock 标记。
3. `RoutePlanningService` 生成初始顺序，或把新景点插入到最后一个进行中、已完成或锁定景点之后，保持现有地点的相对顺序和受保护位置。它只生成一个候选顺序，并使用 Provider 测量该顺序的全部相邻步行路线。
4. E1 `validate_proposal` 在不写候选版本的情况下检查版本 revision、明确选择记录、Place 有效性、Discovery 状态、保护规则和路线段与相邻景点的对应关系。
5. `RouteCritic` 再检查每对相邻景点有对应路线、路线顺序、Provider 名称、距离/耗时范围及几何坐标系一致性。任一检查失败，不会创建 candidate。
6. 通过后，E1 `propose` 在事务中创建 `ItineraryVersion(status=candidate)`、Stop 和 RouteSegment。当前版本不切换。API/后续页面可以从 `ItineraryWorkflowResult` 读取当前版本、候选版本、路线、差异和待确认状态。
7. 接受、拒绝、撤销委托给 E1 `ItineraryService`。接受切换版本，拒绝保留原版本，撤销以历史内容创建新的 active 版本，路线段随版本复制。

Route Agent 的选序策略是确定性单点插入，没有增加遗传算法、LLM 路线生成或新的地图请求重试系统。LLM 不生成路线事实。本工作流的 Route Agent 使用 Markdown Skill 和已授权 Tool，不调用 LLM 生成叙述，因此当前不依赖 LLM Key。Super Agent 和 Critic 负责流程协调和硬约束校验，路线事实由服务和 Provider 提供。

## Critic 与行程保护

保护由 E1 Service 校验和 E3 Critic 共同完成。完成/进行中/锁定景点必须保留原序号和状态；锁定仍为锁定；所有当前行程中的已选景点不能被候选删除；新增景点必须存在有效的用户选择记录。若 Place 曾由 Discovery 产生，必须先把相同 exploration 的 Discovery 状态明确改为 `selected`，再记录 itinerary 用户选择。发现但未选择的地点会在路线规划前拒绝。

Critic 要求路线覆盖候选 Stop 顺序中的相邻景点对，每条路线须包含至少两个同坐标系的 Provider 几何点、非负 Provider 距离与耗时及来源名称。E2 Provider 若没有路线或几何不完整，E3 不生成候选。业务代码不能通过端点直连来补造路线。E1 仍在写入前再次执行相同版本与选点约束，作为最终事务边界。

## 测试与结果

E3 + E1 专项命令：

```text
uv run pytest tests/integration/test_route_workflow.py tests/integration/test_itineraries.py -q
```

结果为 **20 passed，0 failed**。E3 工作流测试覆盖初始路线段、动态候选、差异、接受、拒绝、撤销与历史、未选择 Discovery 拦截、被选 Discovery 加入、后加入景点保护、完成/进行中/锁定位置保护、Provider 失败隔离、Tool Registry 执行记录与 Mock 来源标记。E1 测试继续覆盖 stale revision、两 Session 并发冲突及状态机。

最终全量命令：`uv run pytest tests -q`，结果 **112 passed，0 failed**。原 E2 V3、Phase A-D、E1 和 Phase C 测试均在该全量运行中。

其他检查：

- `uv run alembic check`：`No new upgrade operations detected.`。E3 没有数据库结构变更。
- `uv run python -m compileall -q city_quest`：通过。
- `GET /health/ready`：HTTP 200，响应 `{"status":"ready","database":"ready","request_id":"723d300b-bb1c-47e7-910c-0f1592610438"}`。

## 路线数据来源与验证边界

全量测试及专项测试中的 E3 路线结果来自 `MarkedMockRoutingProvider`，响应及 RouteSegment 均有 `is_mock=true`。E3 没有执行真实高德路线调用。当前 E2 仍使用 V3 `/v3/direction/walking`；本地未配置 `CITYQUEST_AMAP_WEB_SERVICE_KEY`，故线上 Key 权限、长沙路线结果和真实 RouteResponse 到 E3 端到端链路尚未验证。E2 已有的无 Key `provider_not_configured` 测试、请求错误与 Mock 契约测试继续通过。

## 当前边界和未完成事项

- 本阶段通过 Service 工作流消费，未新增 Itinerary REST API 或前端。
- E1 RouteSegment 的外键两端都是行程 Stop。可选 Trip `start_location` 会保存在版本中，但没有独立“行程起点到首个景点”的 RouteSegment 表达；当前路线段覆盖所选景点之间的路程。
- Route Agent 只把新景点插入最后一个位置受保护景点之后，不主动重排原有未完成景点。
- 实际高德线上验证需本机配置 Web 服务 Key 后单独进行，不能由本次 Mock 测试替代。
- Route Agent 的规划策略为确定性实现，没有调用 LLM 做自然语言解释或候选顺序建议。

## Phase F 建议

Phase E3 已完成并暂停。后续获批进入 Phase F 时，应先按 CITY QUEST 完整规格确定 Phase F 对应的业务范围，再以当前真实 Place、Itinerary、Discovery、Routing Provider 和 Agent/Tool/Skill 边界逐项验收。不得把本报告列出的限制默认为 Phase F 已完成。
