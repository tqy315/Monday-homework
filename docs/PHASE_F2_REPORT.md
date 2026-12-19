# Phase F2 移动轨迹与附近景点发现触发报告

## 阶段范围

F2 在 F1 Exploration Session 和位置服务上新增有序 TrailPoint 持久化，并让 Normal 设备位置和 Teacher Demo 方向移动共用 F1 `ExplorationService` 与 `TrailService`。通过 `ExplorationTrackingService` 在位置/轨迹成功写入后调用已有 Phase D `DiscoveryService`。未实现 F3、前端或旧项目改动。

旧项目 `D:\vscode\project\agent-Monday\decision-time-machine` 未修改。F2 只修改 CITY QUEST 主项目。

## 新增和修改文件

新增：

- `city_quest/db/models/exploration.py`：新增 `TrailPoint` ORM。
- `city_quest/repositories/trails.py`：稳定排序、分页读取和 session 内顺序号写入。
- `city_quest/services/trails.py`：共享轨迹写入/读取服务。
- `city_quest/services/exploration_tracking.py`：F1 位置更新、原子轨迹写入、D3 发现调用协调。
- `alembic/versions/20261216_0006_trail_points.py`：创建轨迹表并增加 Discovery Provider 尝试冷却字段。
- `tests/integration/test_exploration_tracking.py`：F2 轨迹、发现、失败边界和 API 查询测试。测试 POI Provider 明确标记 `is_mock=true`。
- `docs/PHASE_F2_REPORT.md`：本报告。

修改：

- `city_quest/db/models/exploration.py`：注册 TrailPoint 模型和约束。
- `city_quest/db/models/__init__.py`、`city_quest/db/base.py`：注册 TrailPoint ORM metadata。
- `city_quest/domain/exploration.py`：新增 TrailPoint 和 Discovery 摘要响应模型。
- `city_quest/repositories/explorations.py`：允许 F2 在同一事务内提交 session CAS 和 TrailPoint。
- `city_quest/repositories/discovery.py`：新增数据库原子 Provider 尝试冷却预约。
- `city_quest/services/explorations.py`：位置保存同事务写轨迹、重复定位去重、GPS 大跳标记 discontinuity、Demo teleport/reset 断线点。
- `city_quest/services/discovery.py`：保留 D3 搜索策略，并在 Provider 调用前原子记录尝试时间，避免故障重试风暴。
- `city_quest/api/explorations.py`：位置更新/Demo 移动接入异步 Tracking Service，增加分页轨迹查询。
- `tests/integration/test_migrations.py`：更新 F2 表集合和 revision 期望。
- `docs/ARCHITECTURE.md`：增加 F2 数据流与 discontinuity 设计。

## TrailPoint 结构

`trail_points` 每行包含 TrailPoint ID、Exploration Session ID、session 内递增 sequence、经纬度、坐标系、位置来源、`is_mock`、GPS accuracy、设备采集时间、服务端接收时间、`is_discontinuity` 和数据库创建时间。唯一约束 `(exploration_session_id, sequence_number)` 保证会话轨迹顺序稳定。Session 外键级联删除对应轨迹点。

位置更新的 Session revision compare-and-set 与 TrailPoint insert 在同一 SQLAlchemy 事务中提交。Provider Discovery 在事务提交后执行。这样 Provider 超时、未配置或返回错误不会撤销已接受的位置/轨迹。异常轨迹插入会回滚 Session 和 TrailPoint 一起提交的事务。

小于 5 厘米的相同位置更新可刷新当前 Fix 时间和 revision，但不会重复新增 TrailPoint。正常位置间距超过 5 公里时保存新点并标记 discontinuity。该阈值是 F2 对异常 GPS 跳跃的确定性边界，不尝试推断交通方式或修正坐标。

## 连续轨迹与 discontinuity

- Teacher Demo 起点成为第一个普通 TrailPoint。
- Teacher Demo 方向移动经 F1 Geodesic 逻辑计算，创建普通连续点。
- `pause`、`resume` 不改变位置，不创建 TrailPoint。
- `teleport`、`reset` 创建 `is_discontinuity=true` 的点，不调用普通移动 Discovery。API 返回 `reason=discontinuity_position`。
- Normal 位置按原始显式坐标系保存。大于 5 公里的跳变会标记 discontinuity 并跳过 Discovery，防止接口消费者误画跨城直线。
- Trail API 返回顺序点及 discontinuity 标记，不生成连接线或轨迹几何。

轨迹查询 API 为 `GET /api/v1/explorations/{session_id}/trail?after_sequence=<n>&limit=<n>`。Cursor 默认 0，limit 默认 200、范围 1 至 500。

Normal 位置更新和 Demo 方向移动仍使用 F1 路由，响应增加最新 TrailPoint 和 Discovery 摘要：

- `POST /api/v1/explorations/{session_id}/position`
- `POST /api/v1/explorations/{session_id}/demo/move`
- `POST /api/v1/explorations/{session_id}/demo/teleport`
- `POST /api/v1/explorations/{session_id}/demo/reset`
- `GET /api/v1/explorations/{session_id}/trail?after_sequence=0&limit=200`

Provider 错误通过 `discovery_summary.error_code` 返回，已经提交的位置和轨迹仍然可读取。传送/重置的摘要为 `discontinuity_position`，不会触发普通移动搜索。

## Discovery 触发流程

Normal 有效设备 Fix 或 Teacher Demo 普通方向移动后，`ExplorationService` 以 CAS 保存 session 和 TrailPoint。`ExplorationTrackingService` 确认这是新建的普通连续轨迹点后调用既有 `DiscoveryService.discover`，传入 session ID、原始坐标和坐标系、source、城市及 Request/Correlation ID。

D3 仍然独占附近搜索半径 800 米、移动阈值 150 米、冷却时间 30 秒、最多 20 个 POI、默认类别、缓存/去重和 discovered 状态。F2 没有复制一份空间判断。Demo teleport/reset 和大幅 GPS 跳点不调用 D3 搜索。

为避免多个并发位置更新在首次搜索或 Provider 故障时重复发请求，`DiscoverySessionState.last_attempted_at` 在调用 Provider 前通过条件更新原子预约。该时间戳限制重复 Provider 请求，但只有成功响应才更新原有 last successful search center/time。调用失败后，位置和 TrailPoint 保留，响应包含稳定 Provider 错误码，冷却过后后续位置事件可以再试。

发现候选保留 D3 返回的来源和 `is_mock`。F2 不将发现项改为 selected/saved，不创建 Itinerary/ItineraryVersion，不调用 Route Agent。测试中的模拟 POI、DiscoveryBatch、Place 来源均明确标记 demo/Mock。

## Normal 与 Teacher Demo 的统一路径

两种模式都由 `ExplorationTrackingService` 持有同一个 F1 `ExplorationService`、`TrailService` 和 D3 `DiscoveryService`。Normal 更新的 Source 固定为 `device_gps` 且 `is_mock=false`，这是客户端报告来源标签，不构成设备硬件真实性验证。Teacher Demo 来源为 `demo_start`、`demo_keyboard`、`demo_teleport`、`demo_reset`，均 `is_mock=true`。

未配置地图 Provider Key 时 D3 返回 `provider_not_configured` 摘要。不会构造替代 POI。Mock 测试使用显式 `ExplicitMockPlacesProvider`，真实 Provider 仍从当前 CITY QUEST 配置生成。

## Migration 与测试

Alembic revision：`20261216_0006`，父 revision：`20261216_0005`。Migration 保留现有表和数据，新增 `trail_points`，并为既有 `discovery_session_states` 增加可空 `last_attempted_at`。F2 没有重建或重复创建 Exploration Session。

迁移实际在项目 CITY QUEST SQLite 上从 `20261216_0005` 执行到 `20261216_0006`。Migration 内容只增加一张有序轨迹表和一个可空 Discovery 尝试时间列，不删除、重建或清空现有表。

F2 专项命令：

```text
uv run pytest tests/integration/test_exploration_tracking.py tests/integration/test_explorations.py tests/integration/test_discovery.py tests/integration/test_migrations.py -q
```

最终验证结果：

- F2 + F1 位置 + D3 Discovery + Migration 专项：`uv run pytest tests/integration/test_exploration_tracking.py tests/integration/test_explorations.py tests/integration/test_discovery.py tests/integration/test_migrations.py -q`，**19 passed，0 failed**。
- 全量回归：`uv run pytest tests -q`，**125 passed，0 failed**，包含 Phase A-F1 全部已有用例。
- `uv run alembic check`：`No new upgrade operations detected.`。
- `uv run python -m compileall -q city_quest`：通过。
- `GET /health/ready`：HTTP 200，数据库状态 ready，Request ID `5acbee79-cd3c-4254-8ef0-b0d5bff9a95c`。

所有新增 POI 响应集成测试使用显式 `is_mock=true` 的 Provider。未配置高德 Key 的 API 流程返回 `provider_not_configured`。本阶段未执行真实高德请求或真实设备定位验证。

## 尚未实现

- 未实现 F3 Geofence、到达判定、行程进度更新、到达后路线重规划或地点介绍。
- 未实现真实设备硬件/浏览器定位真实性校验。
- 未开发前端地图、键盘监听、轨迹回放 UI 或轨迹分析。
- 位置认证仍沿用 F1 当前 owner_id 业务标识边界。
