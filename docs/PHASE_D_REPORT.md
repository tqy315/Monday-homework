# Phase D 总验收报告

## 1. D1、D2、D3 完成范围

### D1 地点领域模型与坐标系统

- `Place`、`PlaceProviderIdentity`、`PlaceDiscoveryBatch`、`PlaceDiscovery` 和 `DiscoverySessionState` 数据模型已建立。
- Place Service 和 Repository 提供来源、更新时间、Provider ID 映射、规范化和去重。
- 坐标明确标注 WGS84、GCJ02 或 BD09。Canonical Place 持久化 WGS84，并保留输入坐标系及 `coordtransform==0.2.1` 来源信息。
- 去重按 Provider ID、同城市规范化名称/地址，以及相似名称加 WGS84 Geodesic 距离阈值执行。

### D2 真实地图 Provider

- `PlacesProvider` Protocol 定义关键词搜索、周边搜索和 Provider ID 详情查询。
- `AmapPlacesProvider` 实现官方 POI v3 Web Service 接口，包含参数校验、GCJ-02 转换、响应标准化、错误分类、超时、有限重试、并发限制、调用预算和脱敏记录。
- 没有 Key 时调用返回 `provider_not_configured`，应用启动不依赖 Key。

### D3 动态周边景点发现

- Discovery Service 默认半径 800 米、移动阈值 150 米、冷却时间 30 秒、每次最多 20 个 POI。
- Service 负责坐标转换、Geodesic 距离、触发判断、冷却、缓存、批次持久化、Provider ID/Canonical Place 去重和状态更新。
- `discover_nearby_places` 是真实 Tool Registry 工具，需要 `places:discover` 权限，并记录工具调用。
- `DiscoveryWorkflow` 先调用工具，再把工具证据交给 `DiscoveryAgent` 解释和筛选。Agent 不能执行空间计算、写数据库或制造未知地点 ID。
- 新发现只进入 `discovered`。用户明确更新后才会成为 `selected` 或 `saved`，D3 没有自动行程写入逻辑。

## 2. 数据库与 Migration

新增并实际应用：

- `alembic/versions/20261216_0002_places.py`
- `alembic/versions/20261216_0003_discovery.py`

新数据库路径为 `data/city_quest.sqlite3`，当前 revision 为 `20261216_0003`。结构包含 `places`、`place_provider_identities`、`place_discovery_batches`、`place_discoveries`、`discovery_session_states`。`uv run alembic check` 输出 `No new upgrade operations detected.`

旧 Decision Time Machine 数据库和归档未修改。归档 SHA-256 为 `16D97E731F18DEDB4D39E046A12AD758B479E431558251D3F204B48CA5682177`。

## 3. 坐标转换验证

转换使用固定版本 `coordtransform==0.2.1`，支持六种方向转换。测试使用公开北京控制点 WGS84 `(116.404, 39.915)` 与对应 GCJ-02/BD-09 值，并检查长沙范围点往返误差低于 2 米。输入经纬度范围、有限数值、缺失坐标系和不支持的坐标系均有边界测试。

## 4. 高德文档依据与真实调用结果

实现依据高德 Web Service POI 搜索、坐标转换、错误码和流量限制官方文档。当前运行环境没有 `CITYQUEST_AMAP_WEB_SERVICE_KEY`，因此没有发起真实高德请求。实际无 Key 调用结果为 `provider_not_configured`，HTTP 状态映射为 503。

D2 测试使用 HTTPX `MockTransport` 验证 Adapter 的真实请求构造和解析路径。Mock 响应明确带 `is_mock`/`source_type=demo` 语义，不能代表线上高德结果。

## 5. 长沙六个候选地点

五一广场、太平老街、天心阁、橘子洲、岳麓山、湖南博物院均未预置到代码、数据库或 Mock 结果中。当前没有把记忆中的坐标、地址、开放时间或票价当作事实。配置 Key 后，需要通过 D2 关键词搜索逐个取得并记录 Provider ID、GCJ-02 坐标、地址、来源和返回时间，之后才能标记验证状态。

## 6. Discovery 真实执行流程

位置输入 → WGS84 规范化 → 移动阈值和冷却判断 → Tool Registry 参数/权限校验 → Places Provider 周边搜索 → Place Service 规范化和去重 → discovery batch/session/discovery 持久化 → Discovery Agent 基于候选证据解释和筛选 → 用户明确选择后更新状态。

Provider 未配置时在 Provider 边界失败，不产生候选或伪造地点。

## 7. Agent、Tool Registry 集成证据

`tests/integration/test_discovery.py::test_discovery_tool_and_agent_use_real_registry_boundary` 验证了 Registry 工具执行记录、`places:discover` 权限、Mock Provider 候选和 Discovery Agent 的结构化筛选结果。Agent 输出的 Place ID 必须来自 Tool 输出候选集合。

## 8. 测试结果

- D1 专项：10 passed。
- D2 专项：22 passed。
- D3 专项：4 passed。
- 全量 `uv run pytest tests -q`：**63 passed，0 failed**。
- `uv run python -m compileall -q city_quest`：通过。
- `uv run alembic check`：通过。

所有测试数据库使用 pytest 临时目录，未操作旧数据库。LLM 和地图测试均使用显式 Mock 或未配置错误，不依赖付费 API Key。

## 9. 尚未完成的内容

- 尚未执行真实高德线上调用，长沙六个候选地点尚未验证。
- 尚未实现路线重规划、人物移动与轨迹、Geofence、Arrival Event、Guide Knowledge Retrieval。
- 尚未开发前端。

## 10. Phase E 计划

Phase E 应在确认 Provider Key 和候选地点验证策略后，先实现 Exploration/Itinerary 基础状态与路线 Provider 边界，再按规格实现路线规划和动态重规划。移动、Geofence、到达事件和 Guide 知识检索应继续按确定性 Service、独立 Provider 和 Agent Workflow 分层实现。当前 Phase D 已停止，等待审核，不自动进入 Phase E。
