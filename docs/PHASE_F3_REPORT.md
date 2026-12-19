# Phase F3 到达检测、行程进度与路线更新报告

## 范围

F3 在 F1/F2 位置与轨迹服务上加入确定性 Geofence、幂等 ArrivalEvent 和到达后行程路线候选。正常位置使用地理距离检测，Teacher Demo 使用明确标记的手动到达操作。进度更新复用 E1 `ItineraryService`，剩余路线候选复用 E2 Provider、E3 Route Agent、Critic 和版本确认机制。

没有开发前端、F3 外的移动功能、Guide Agent 或自动景点讲解。到达成功后只更新进度并返回事件/路线候选信息，不自动展示 Place 介绍，不调用 LLM 讲解。

## 文件变更

新增：

- `city_quest/domain/arrivals.py`：到达来源、事件快照和工作流响应合同。
- `city_quest/db/models/arrival.py`：ArrivalEvent 表模型。
- `city_quest/repositories/arrivals.py`：事件查询、去重查询和事务内插入。
- `city_quest/services/arrivals.py`：GeofenceService、到达目标判定、事件/行程进度原子提交、剩余路线协调。
- `city_quest/api/itineraries.py`：获取当前/历史行程及明确接受/拒绝候选版本。
- `city_quest/api/places.py`：按 Place ID 读取已规范化景点详情。
- `alembic/versions/20261216_0007_arrival_events.py`：会话到行程关联、到达事件表、`route_updated` 版本原因约束。
- `tests/integration/test_arrivals.py`：Geofence、进度、幂等、剩余路线候选及 REST 端到端测试。
- `docs/PHASE_F3_REPORT.md`：本报告。

修改：

- `city_quest/domain/exploration.py`：允许会话绑定 itinerary，并在位置响应增加 arrival_summary。
- `city_quest/domain/itinerary.py`、`city_quest/db/models/itinerary.py`：增加 route_updated 候选版本原因。
- `city_quest/db/models/exploration.py`：增加可空 itinerary_id 外键。
- `city_quest/db/models/__init__.py`、`city_quest/db/base.py`：注册 ArrivalEvent metadata。
- `city_quest/repositories/itineraries.py`、`city_quest/services/itineraries.py`：验证 session 与 active owner/city itinerary 关联，并允许到达流程在外层事务内调用完成状态转换。
- `city_quest/services/route_planning.py`、`city_quest/agents/routes.py`：新增剩余路线测量和 E3 route_updated 候选工作流，保留完成前缀路线并通过 E1 确认机制等待用户接受。
- `city_quest/services/explorations.py`、`city_quest/services/exploration_tracking.py`：会话关联 itinerary，位置更新后调用 F3 到达检测；手动 Demo 到达进入同一到达 Service。
- `city_quest/api/explorations.py`、`city_quest/main.py`：到达事件查询、Manual 到达结果和 REST 路由注册。
- `tests/integration/test_migrations.py`、`tests/integration/test_explorations.py`：迁移验收和 F1 API 响应预期更新。
- `docs/ARCHITECTURE.md`：补充 F3 数据流和事务边界。

旧 Decision Time Machine 项目及数据库没有修改。没有复制旧项目密钥。

## Geofence 与到达检测

`GeofenceService` 使用现有 `CoordinateTransformer` 将用户和 Place 坐标统一为 WGS84，并复用 Phase D 的 `distance_m` GeographicLib 空间距离实现。围栏半径读取 Place 的 `geofence_radius_m`，默认由已有模型配置为 100 米。GPS 判断采用保守精度规则 `distance_m + accuracy_m <= geofence_radius_m`。没有有效 Place 坐标、坐标未进入围栏、GPS fix 过期、来源不符或位置点为 discontinuity 时不会产生到达事件。

正常模式只处理 F1/F2 接收的设备位置点。该 source 表示客户端报告设备位置，不代表服务端认证了物理 GPS 硬件。教师手动触发显式使用 `demo_manual`，没有 GPS accuracy/distance 声明，不冒充硬件定位。

探索会话只有在创建时明确指定 `itinerary_id`，且该行程为相同 owner/city 的 active Trip/Itinerary 时，才会执行行程到达检测。未绑定行程的会话仍可使用 F1/F2 位置、轨迹和 Discovery。目标 Stop 取当前唯一的 `in_progress` Stop；没有进行中 Stop 时取顺序中的第一个 `planned` Stop。非目标 Place 不会完成。

## ArrivalEvent 幂等与一致性

ArrivalEvent 关联 Exploration Session、Itinerary、完成后 ItineraryVersion、Place、source、事件时间、GPS 距离和 Place 围栏半径。唯一约束 `(exploration_session_id, place_id)` 防止同一会话对同一景点重复完成。重复教师点击返回原事件的 duplicate 摘要，不再变更进度或创建路线版本。

到达事件写入和 `ItineraryService.mark_stop_completed` 状态转换处于同一 SQLAlchemy 事务。事件 insert、revision compare-and-set 或 stop/version 创建中任一步失败都会整体 rollback。完成状态提交成功后，路线 Provider 调用才会开始，因此 Provider 不可用不会撤销已确认的实际到达进度。

## 到达后的剩余路线更新

到达后 `ItinerarySuperAgent.propose_route_update_after_arrival` 调用 Route Agent 和已注册 walking-route Tool。RoutePlanningService 保持 Stop 顺序和所有状态，只复用已完成前缀路线，对到达锚点到后续景点的相邻路段重新调用 E2 RoutingProvider。Critic 验证完整相邻路段覆盖、Provider 距离/耗时/几何和坐标系，然后通过 E1 `validate_proposal` 再次检查 completed、in-progress、locked、user-selected 和 revision 保护规则。

通过检查的路线成为 `route_updated` candidate，当前完成状态版本保持 active，等待用户通过 E1 accept/reject 接口确认。失败或 Provider 未配置时响应包含 `route_update_error_code`，不创建部分候选、不更改活动路线。所有景点完成后返回无剩余目标状态，不创建空路线候选。

路线服务只生成数据候选，不调用 Guide Agent、不自动介绍景点。显式 Place details GET 只返回数据库中的已规范化 PlaceRecord，不生成讲解内容。

## API

- `POST /api/v1/explorations` 可关联 `itinerary_id`。
- Normal 位置和 Demo 位置更新响应的 `arrival_summary` 提供是否到达、原因、事件、完成后活动快照、路线候选或路线失败编码。
- `POST /api/v1/explorations/{session_id}/demo/arrival-trigger` 由教师明确触发 `demo_manual` 到达。
- `GET /api/v1/explorations/{session_id}/arrivals` 查询到达事件历史。
- `GET /api/v1/itineraries/{itinerary_id}` 查询当前 Stop 状态、活动路线和几何。
- `GET /api/v1/itineraries/{itinerary_id}/history` 查询版本历史。
- `POST /api/v1/itineraries/{itinerary_id}/accept` 和 `/reject` 明确确认或拒绝候选。
- `GET /api/v1/places/{place_id}` 显式读取 Place 详情，不触发 AI 讲解。

## 数据库迁移

F3 Alembic revision 为 `20261216_0007`，父 revision 为 `20261216_0006`。增加 `arrival_events`、nullable `exploration_sessions.itinerary_id` 外键和 `route_updated` 的 ItineraryVersion check constraint。迁移使用 Alembic SQLite batch migration 保留旧记录，并未修改历史 migration。升级前默认数据库在 `0006`，trips、itineraries、versions、places、exploration_sessions 和 trail_points 表均为 0 行；SQLite `integrity_check` 为 `ok`。升级后 revision 为 `0007`，integrity check 仍为 `ok`。

## 测试及线上验证

实际验证结果：

- F3 + 相关 F1/F2/E1/迁移专项：`uv run pytest tests/integration/test_arrivals.py tests/integration/test_itineraries.py tests/integration/test_route_workflow.py tests/integration/test_explorations.py tests/integration/test_exploration_tracking.py tests/integration/test_migrations.py -q`，**39 passed，0 failed**。
- Phase A-F2 全量回归：`uv run pytest tests -q`，**129 passed，0 failed**。
- `uv run alembic check`：`No new upgrade operations detected.`。
- `uv run python -m compileall -q city_quest`：通过。
- `GET /health/ready`：HTTP 200，database ready，Request ID `146d0583-3a36-4518-8587-3e8c5c6bda24`。

Geofence Service 和路线 Provider 的业务测试使用确定性 fixture/明确标记的 Mock RoutingProvider，不依赖 API Key。线上高德路线未执行，真实 GPS 硬件也未验证。配置缺失时到达进度仍可提交，路线更新明确返回 `provider_not_configured`，活动完成版本和旧路线不会被候选失败覆盖。

## 当前未实现

- 未有前端地图、到达弹窗、人物动画或键盘监听。
- 未有自动讲解、Guide Agent 或语音播放。
- 未有 WebSocket/SSE 推送；客户端可用 REST 获取位置响应、当前行程、历史事件和版本。
- 未有身份认证层，owner_id 继续遵循 F1/F2 的现有边界。

旧 Decision Time Machine 目录没有执行任何写入操作。本次代码、测试、Migration 和文档改动均位于 CITY QUEST 项目目录。只读检查显示旧目录最新文件修改时间为 2026-12-15。
