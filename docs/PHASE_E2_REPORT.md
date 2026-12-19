# Phase E2 步行路线 Provider 完成报告

## 阶段边界

本阶段只实现步行路线 Provider、E1 RouteSegment 映射和测试。没有开发 Route Agent、动态重规划、前端或路线持久化工作流。Provider 只返回结构化路线数据，不写行程数据库。

## 文件变更

- 新增 `city_quest/providers/routing/amap.py`，实现 AMap Web Service walking Adapter。
- 修改 `city_quest/providers/contracts.py`，增加有序 `RouteStep`、完整路线几何状态、Provider request ID 和 `RouteResponse.to_route_segment_values()` 映射。
- 修改 `city_quest/providers/routing/base.py` 与 `city_quest/providers/routing/__init__.py`，扩展 trace 参数并增加配置工厂。
- 修改 `city_quest/providers/places/amap.py` 的共用调用记录契约允许 `walking_route` operation。路线 Provider 复用 `AmapUsageTracker` 的本地分钟/每日预算机制。
- 修改 `city_quest/core/config.py`，将 `routing_provider` 校验为 `none` 或 `amap`。
- 修改 `city_quest/runtime.py`，在应用 Runtime 创建和关闭阶段管理 Routing Provider。
- 修改 `.env.example`，说明 `CITYQUEST_ROUTING_PROVIDER=amap` 与 Places 共用 `CITYQUEST_AMAP_WEB_SERVICE_KEY`。
- 修改 `docs/ARCHITECTURE.md` 和 `docs/PROVIDER_CONFIGURATION.md`，记录 E2 的 Provider 边界、文档依据和配置方法。
- 新增 `tests/unit/test_amap_routing.py`。
- 没有数据库 Migration，E1 RouteSegment 已能承载本阶段的数据。

## 高德官方文档核实

于 **2026-12-15** 通过 HTTP 读取并核对以下高德官方文档：

- 路径规划（基础 API 文档 / Web 服务 API）：[https://lbs.amap.com/api/webservice/guide/api/direction](https://lbs.amap.com/api/webservice/guide/api/direction)
- Web 服务坐标转换：[https://lbs.amap.com/api/webservice/guide/api/convert](https://lbs.amap.com/api/webservice/guide/api/convert)
- 错误码说明：[https://lbs.amap.com/api/webservice/guide/tools/info](https://lbs.amap.com/api/webservice/guide/tools/info)
- 流量限制说明：[https://lbs.amap.com/api/webservice/guide/tools/flowlevel](https://lbs.amap.com/api/webservice/guide/tools/flowlevel)

实现采用官方路径规划页面中的 `GET https://restapi.amap.com/v3/direction/walking`。`key`、`origin`、`destination` 是必填项。端点参数格式为经度在前、纬度在后，坐标小数最多 6 位。请求设置 `extensions=all` 和 `output=JSON`，以请求完整路线字段。官方页面说明步行规划最大支持 100 km；步行专用策略 `3` 有单独的 5 km 适用限制，本 Adapter 不发送该可选策略。

响应根据官方字段 `status`、`infocode`、`route.paths[]`、`distance`、`duration`、`steps[]` 解析。路线与分段距离单位为米，耗时单位为秒。步骤按原始列表顺序输出，读取 `instruction`、可选 `road`/`orientation`、`distance`、`duration` 和 `polyline`。步行 `polyline` 格式为 `lon,lat;lon,lat`。`extensions=all` 请求保证请求完整结果字段。

AMap Web Service 使用 GCJ-02。WGS84、GCJ-02 和 BD-09 输入均经过 Phase D 的 `CoordinateTransformer` 规范化为 GCJ-02，出站坐标格式化至 6 位小数。响应路线点显式标记为 GCJ-02，不混用不同坐标系。

## Provider 执行行为

- 只允许 `travel_mode=walking`。
- Key 使用 `Settings.amap_web_service_key` 的 `SecretStr`，没有 Key 时应用可启动，调用返回 `provider_not_configured`。
- 复用现有 AMap timeout、最大重试、并发和分钟/每日预算配置。
- 超时映射为 `provider_timeout`，HTTP/传输服务故障映射为 `provider_unavailable`，Key 错误映射为 `authentication_failed`，参数错误映射为 `invalid_request`，配额错误映射为 `rate_limited`，非法响应映射为 `invalid_provider_response`，空路线映射为 `route_not_found`。
- 仅对超时、连接错误、HTTP 429、可重试的配额频率错误和 AMap 暂时忙碌错误执行有限重试。无效请求、鉴权失败和日配额耗尽不重试。
- 路线几何由各 walking step 的 provider polyline 按返回顺序拼接，相邻重复边界点去重。任一步缺少 polyline 时，总路线几何为 `null`、`geometry_status=unavailable` 并附带 warning。Provider 不连接端点、不计算直线距离，也不生成模拟路线。
- 每次 HTTP 尝试写入复用的 `ProviderCallRecord`，包含操作、请求/关联 ID、耗时、状态、HTTP 状态、Provider 请求 ID 和错误码。日志只记录这些脱敏元数据，不记录 Key、坐标或请求 URL 参数。

## E1 RouteSegment 兼容性

`RouteResponse.to_route_segment_values()` 将一条完整起终点路线映射为 E1 单个 leg 的 RouteSegment 字段：version ID、序号、起终 stop ID、walking mode、Provider distance/duration、GCJ-02 geometry、坐标系、Provider 名称和 Mock 标记。该方法只构造数据，不写数据库。`tests/unit/test_amap_routing.py::test_provider_response_maps_directly_to_e1_route_segment` 使用实际 E1 ORM 模型构造 `RouteSegment` 并检查距离、耗时、geometry、坐标系和 `is_mock`。

## 真实服务与 Mock

当前环境没有可用的 `CITYQUEST_AMAP_WEB_SERVICE_KEY`。未执行真实高德路线请求，未验证线上 Key 权限或线上 Changsha 路径结果。缺少 Key 的真实 Adapter 调用测试明确得到 `provider_not_configured`。

所有有响应的 Provider 测试都使用 HTTPX `MockTransport`，Mock JSON 只用于验证请求构造、错误映射和响应解析，不代表真实路线服务数据。测试构造器显式设置 Adapter `is_mock=true`，返回的 RouteResponse、ProviderCallRecord 和 E1 RouteSegment 均保留此标记。生产 Provider 工厂使用默认 `is_mock=false`。

## 测试和验收

E2 专项命令：`uv run pytest tests/unit/test_amap_routing.py tests/unit/test_provider_contracts.py tests/unit/test_amap_provider.py -q`。

专项测试结果：**44 passed，0 failed**。覆盖正常响应、距离/耗时、多段顺序、路线与分段几何、WGS84/GCJ-02/BD-09 转换、坐标范围、请求参数、walking-only 边界、非法响应、空路线、缺失和异常 geometry、HTTP/API 错误分类、超时、连接错误、重试边界、无 Key、本地预算、日志脱敏和 E1 ORM 映射。

全量命令 `uv run pytest tests -q`：**103 passed，0 failed**，包含 Phase A-D 与 E1 回归。`uv run alembic check` 输出 `No new upgrade operations detected.`，当前 revision 为 `20261216_0004`，E2 没有新增 Migration。`uv run python -m compileall -q city_quest` 通过。

已使用 `CITYQUEST_ROUTING_PROVIDER=amap` 且没有 API Key 实际启动 Uvicorn，并请求 `GET /health/ready`。HTTP 响应为 `200`，JSON 为 `{"status":"ready","database":"ready",...}`。之后通过 Async Provider 调用测试确认无 Key 返回 `provider_not_configured`。`Settings` 检查显示 `amap_web_service_key_configured=false`，所以没有真实高德路线调用。

## 尚未实现及 E3 建议

- 没有真实 Key 时线上 API 权限、配额和长沙路线仍未验证。
- 没有将路线写入 itinerary 版本，也没有自动优化 stop 顺序。
- E3 应通过 Route Agent → 确定性行程规划 Service → Critic → E1 `propose/accept/reject/undo` 流程协调路线。Agent 不直接访问数据库；无路线或无几何时保留 nullable/unavailable 结果，不以直线距离代替。
