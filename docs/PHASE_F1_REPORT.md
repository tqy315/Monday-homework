# Phase F1 位置接入与移动控制基础报告

## 实现范围

F1 新增统一的 Exploration Session 位置状态，支持 normal 客户端位置更新与 teacher demo 确定性移动。两种模式共用同一数据库模型、Repository、Service 和 API 资源。服务保留最新位置快照及来源，不写位置历史或轨迹。

真实位置接口接收浏览器/客户端提交的坐标和采集时间，验证经纬度、显式坐标系、定位精度、时区、时间新鲜度和并发 revision。服务器把这类输入记录为 `device_gps`、`is_mock=false`，但没有真实设备或浏览器权限集成，因此这只表示客户端报告为设备位置，不是硬件真实性证明。

演示位置必须由调用方给出明确起点，使用 `is_mock=true` 和 `demo_start`、`demo_keyboard`、`demo_reset` 或 `demo_teleport` 来源。移动方向由普通 Python 逻辑通过 GeographicLib 按配置米数进行 WGS84 测地正算，再转换回演示会话坐标系。暂停阻止方向移动，继续恢复移动，重置返回会话起点，传送只替换最新位置快照。

模式切换约束为 normal 首个设备位置之前可切到 teacher_demo，teacher_demo 暂停后可切回 normal。切回 normal 会清除演示位置并进入 `awaiting_location`，必须等待新的客户端位置输入，不会把演示坐标重新标记为 GPS。手动演示到达接口只接受教师触发并返回 `arrival_detection_performed=false`，不做 F3 到达检测。

## 新增和修改文件

新增：

- `city_quest/domain/exploration.py`：模式、状态、来源、位置 Fix、请求及响应 Schema。
- `city_quest/db/models/exploration.py`：`ExplorationSession` 最新位置状态 ORM 模型。
- `city_quest/repositories/explorations.py`：会话创建、读取及基于 revision 的 compare-and-set。
- `city_quest/services/explorations.py`：位置验证、坐标保留、并发保护、确定性演示移动、模式状态转换。
- `city_quest/api/explorations.py`：`/api/v1/explorations` REST 路由。
- `alembic/versions/20261216_0005_exploration_sessions.py`：新建 ExplorationSession 数据表和索引。
- `tests/integration/test_explorations.py`：数据库、Service 和 API 行为测试。
- `docs/PHASE_F1_REPORT.md`：本报告。

修改：

- `city_quest/core/config.py`：新增 `CITYQUEST_DEMO_MOVE_STEP_M`，默认 10 米，范围大于 0 且不超过 100 米。
- `.env.example`：添加安全的演示步长配置示例。
- `city_quest/core/errors.py`：增加位置无效/过期、会话不存在/冲突和状态错误编码。
- `city_quest/db/models/__init__.py`、`city_quest/db/base.py`：注册 ExplorationSession ORM metadata。
- `city_quest/main.py`：挂载 Exploration API。
- `docs/ARCHITECTURE.md`：记录 F1 数据和控制边界。
- `tests/integration/test_migrations.py`：更新新表集合和 Alembic revision 预期。

旧 Decision Time Machine 项目和数据库未修改。没有接入旧 `.env` 或密钥。

## 数据模型和 Migration

Migration revision 为 `20261216_0005`，父 revision 为 E1 的 `20261216_0004`。新表 `exploration_sessions` 保存会话 ID、owner、city、normal/teacher_demo 模式、awaiting_location/active/paused/ended 状态、当前 PositionFix JSON、demo 起点 JSON、演示步长、revision 和时间戳。数据库约束限制 mode、status、正数 revision 和正步长。

current_position 保存原始 longitude/latitude 与坐标系标签、source、accuracy（仅 GPS）、captured_at、received_at 和 is_mock。F1 不建立逐点 PlayerPosition 表，因此不会提前持久化 F2 轨迹。

## 位置服务调用流程

API 解析 Pydantic DTO → `ExplorationService` 校验模式、来源、时间和坐标要求 → `ExplorationRepository` compare-and-set 更新指定 revision → 返回统一 `ExplorationSessionSnapshot`。状态写入采用 `expected_revision` 条件更新，重复按键事件或并发请求使用旧 revision 会得到统一 409 错误。

位置不会在 API Handler 中转换或写 SQL。坐标转换复用 Phase D `CoordinateTransformer`。数据库保存客户端原始坐标及其明示坐标系。演示位置计算时先转换到 WGS84 做米制 Geodesic 移动，再转换回 demo 起点声明的坐标系。

normal fix 允许最多 500 米的客户端报告精度，要求大于 0；拒收采集时间早于服务端当前 15 分钟、超前服务端时间 60 秒以上、以及不比现有 fix 更新的样本。位置输入 schema 明确要求坐标系统，不能省略。

## Normal 与 Teacher Demo 的区别

| 属性 | Normal | Teacher Demo |
|---|---|---|
| 初始状态 | `awaiting_location`，位置为空 | 要求显式 start location，创建后 `active` |
| 位置来源 | 服务端记录为 `device_gps` | `demo_start`、`demo_keyboard`、`demo_reset`、`demo_teleport` |
| `is_mock` | `false` | `true` |
| 精度字段 | 必填且范围 `0 < accuracy_m <= 500` | 留空，不伪装成 GPS 精度 |
| 移动 | 接收时间戳的新设备位置 | 按方向和配置米数用 GeographicLib 确定性移动 |
| 坐标系统 | 每次 Fix 明确保留客户端声明 | 使用起点坐标系，内部移动通过 WGS84 转换 |
| 历史轨迹 | 不保存 | 不保存，传送不产生路径 |

真实浏览器权限申请、设备 GPS 硬件读取和权限拒绝交互未实现。客户端不可用或用户拒绝权限时应不调用位置更新接口，不能用 demo 点替代 GPS 点。

## API 列表

| 方法 | 路径 | 行为 |
|---|---|---|
| `POST` | `/api/v1/explorations` | 创建 normal 或 teacher_demo session |
| `GET` | `/api/v1/explorations/{session_id}` | 读取会话和当前最新位置 |
| `POST` | `/api/v1/explorations/{session_id}/position` | 提交带 accuracy、captured_at 和 expected_revision 的设备位置 |
| `POST` | `/api/v1/explorations/{session_id}/mode` | 在状态允许时切换模式，切换时不复用另一模式的位置 |
| `POST` | `/api/v1/explorations/{session_id}/demo/move` | `up`、`down`、`left`、`right` 移动固定配置步长 |
| `POST` | `/api/v1/explorations/{session_id}/demo/pause` | 暂停演示移动 |
| `POST` | `/api/v1/explorations/{session_id}/demo/resume` | 继续演示移动 |
| `POST` | `/api/v1/explorations/{session_id}/demo/reset` | 返回显式演示起点 |
| `POST` | `/api/v1/explorations/{session_id}/demo/teleport` | 直接替换演示位置，不产生轨迹 |
| `POST` | `/api/v1/explorations/{session_id}/demo/arrival-trigger` | 确认教师手动触发；不执行到达检测 |

## 测试和实际验证

专项命令：`uv run pytest tests/integration/test_explorations.py -q`，结果 **7 passed，0 failed**。覆盖真实位置 DTO 行为、WGS84/GCJ-02 标签保留、无效坐标、过期/重复 Fix、方向移动、暂停/恢复、旧 revision 重复按键冲突、重置、传送、模式切换来源隔离和手动到达触发边界。服务端“GPS”测试是 HTTP/Service 输入测试，不是实际硬件模拟或设备验证。

最终验证结果：

- F1 专项：`uv run pytest tests/integration/test_explorations.py -q`，**7 passed，0 failed**。
- Migration 专项：`uv run pytest tests/integration/test_explorations.py tests/integration/test_migrations.py -q`，**9 passed，0 failed**。
- 全量回归：`uv run pytest tests -q`，**119 passed，0 failed**，包括 Phase A-E3 测试。
- 项目数据库从 `20261216_0004` 升级到 `20261216_0005`，只新增 `exploration_sessions` 表和索引，既有表与数据没有迁移或删除。
- `uv run alembic check`：`No new upgrade operations detected.`。
- `uv run python -m compileall -q city_quest`：通过。
- `GET /health/ready`：HTTP 200，数据库 ready。测试响应 request ID 为 `f60bb67b-8c30-4fd7-b058-cb16861ee827`。

尚未配置或实际验证真实 GPS 浏览器权限、设备定位源准确性与真实移动环境。没有声称完成真实设备端到端验证。

## 尚未完成

- 未保存位置历史/轨迹。
- 未在位置变化时触发附近 POI Discovery。
- 未实现 Geofence、景点到达检测或到达后的行程进度更新。
- 手动演示到达仅返回确认状态，不会生成 Arrival Event。
- 未开发前端地图或键盘监听。
- 没有接入登录授权层，`owner_id` 目前是创建请求中的业务标识，不可作为生产身份验证。

## Phase F2 计划

等待 F1 审核后，F2 可新增有序 TrailPoint 持久化、真实/演示位置更新触发轨迹记录和阈值控制的 Discovery Service 调用。传送点应记录为 discontinuity，不能生成跨城直线段。所有点继续保留坐标系、来源、时间和 Mock provenance。F2 不应在未获批前开发。
