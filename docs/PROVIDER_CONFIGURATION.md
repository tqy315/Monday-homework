# CITY QUEST Provider 选型与配置设计

Provider Adapter 状态以当前代码及真实验收记录为准。AMap Web Service POI、AMap walking-route 和 OpenAI-compatible structured-output Adapter 已实现。2026-12-16 的真实 Provider 验收对 AMap POI、步行路线及 OpenAI-compatible 模型各执行了少量真实请求，结果记录在 `docs/REAL_PROVIDER_ACCEPTANCE_REPORT.md`。Phase 1 修复 AmapView 容器挂载顺序后，浏览器复验确认 SDK、地图实例、图层和瓦片请求均已启动。Knowledge Provider Protocol 存在，Knowledge Retrieval API/业务服务未实现。

Phase D1 pins `coordtransform==0.2.1` for deterministic WGS84/GCJ02/BD09 transformations. Phase D2 uses the current AMap Web Service Search POI documentation for API path/parameters. Phase E2 uses the official AMap Web Service walking direction API. The AMap Web Service key remains optional at startup and required only when an actual AMap request is made. Phase D3 consumes the normalized Places Protocol and does not call AMap directly. The Super Agent Loop reads `CITYQUEST_SUPER_AGENT_MAX_ITERATIONS` (default 8, hard maximum 8) and `CITYQUEST_SUPER_AGENT_MAX_SECONDS` (default 90 seconds, hard maximum 180 seconds). The shared finite limit covers discovery, route, and Critic steps in each task.

Initial trip planning and revisions use the same Places, Routing, and LLM settings and bounded Loop. Each Discovery action can search up to four selected topics, each with a maximum of ten Provider results, and a planning request is limited to six keyword searches. Real walking legs continue to use the E2 adapter. Other transport preferences retain their requested mode and are marked as unsupported for measured route calculation. Travel expense budgeting is not part of the current planning workflow.

Phase 6 photo-source review checked the official AMap Web Service POI search response documentation at `https://lbs.amap.com/api/webservice/guide/api/search` on 2026-12-17. The documented `photos` field is limited to hotel-related POIs, is described as gradually deprecated, and provides no attribution or license fields in the POI photo schema. It is therefore not used for attraction imagery. The Places Protocol and AMap adapter do not currently return attraction photos, and no other photo Provider is configured. The client continues to show an explicit placeholder when no reliable Place-linked photo is available. No photo API key is required or added.

Phase 8 revalidation on 2026-12-17 used the configured local Providers. Two real AMap keyword searches for 岳麓山 and 橘子洲 returned provider records with GCJ-02 coordinates and `is_mock=false`; one real walking route returned provider distance, duration, steps and GCJ-02 polyline. The returned POI set included non-attraction noise such as residential and parking facilities, so API success does not mean every result is itinerary-eligible. A minimal OpenAI-compatible structured request passed Pydantic validation in one attempt. A separate full AI trip-planning request ended in Loop timeout during the first Super Agent decision and did not produce a candidate. See `docs/FINAL_ACCEPTANCE_REPORT.md` for sanitized timings and result classification.

Conversational revisions use the same Places, Routing, and LLM settings. A requested added Place is searched through the configured Places Provider and must have an eligible category and usable coordinates before Route Agent may schedule it. The final schedule is checked with the existing Routing Provider and itinerary invariants. With an unconfigured LLM, the revision Loop returns `provider_not_configured` and creates no candidate. With an unconfigured Places Provider, requests needing a new Place fail without creating a candidate. A route Provider failure also leaves the activity version unchanged. Manual edits use only Place records already returned by search or discovery and require route validation.

## Provider 责任

| Adapter | 责任 | 当前代码状态 | 配置/验证边界 |
| --- | --- | --- | --- |
| Places | 关键词和周边 POI 查询、详情、来源和坐标系统声明 | `PlacesProvider` Protocol、AMap Adapter 和明确的未配置错误行为 | 根目录 `.env` 中配置 `CITYQUEST_PLACES_PROVIDER` 与服务端 `CITYQUEST_AMAP_WEB_SERVICE_KEY`；真实请求结果见验收报告 |
| Routing | 单段步行路线、距离、时长、分段和 GCJ-02 几何 | `RoutingProvider` Protocol、AMap walking Adapter 和明确的未配置错误行为 | 配置 `CITYQUEST_ROUTING_PROVIDER` 与服务端 Web Service Key；真实路线调用结果见验收报告 |
| Knowledge | 独立知识来源检索 Adapter | 只有 Protocol/未配置行为，没有 Knowledge Retrieval API 或实际 Adapter | 实际接入前定义来源、授权与检索 Provider |
| LLM | 结构化 Agent 输出，供应商可替换 | OpenAI-compatible Adapter、超时、错误分类和有界重试已实现；有限 Super Agent Loop 已接入行程地点候选 API | 配置 `CITYQUEST_LLM_PROVIDER`、`CITYQUEST_OPENAI_API_KEY`、模型及可选 Base URL；真实调用状态见验收报告 |
| Browser Map | AMap JavaScript SDK 地图显示 | 前端 SDK Loader 和 `AmapView` 已实现；Phase 1 修复容器挂载时序后，Phase 8 Edge 浏览器验收观察到 map instance、3 个 marker、route layer 和 12 个 AMap/Autonavi 资源 HTTP 200 | `frontend/.env` 使用独立的 `VITE_AMAP_JS_KEY` 和 `VITE_AMAP_SECURITY_CODE`，不要填写 Web Service key |

同一个供应商可以被多个 Adapter 使用，但业务 Service 不能直接依赖供应商 SDK。POI 搜索与路线作为不同 capability 配置、不同错误域和不同测试契约。

## 候选验证项

当前 AMap POI 与步行路线真实请求已通过少量验收，不代表所有城市、接口、Key 权限或配额均完成验证。每次验收仍需记录官方 API、实际调用能力、Key 权限、配额/费用、缓存许可和字段变化。供应商 API 的参数或返回值不能从旧项目或静态样例推断。

Knowledge Provider 首选保存来源 URL、发布方、检索时间、摘要和验证状态；不存未经许可的大段全文。评估独立 Web Search 时需验证目标网络可达性、来源质量、使用许可、频率和成本。网页文本是不可信输入，不能视作 Prompt 指令。

LLM Adapter 负责超时、速率限制、结构化结果校验和错误映射。API 格式兼容不代表服务区域、网络可达性、数据驻留或服务条款相同，部署地确认前不锁定供应商。

## `.env.example` 规划

Phase B 在全新项目创建此文件，只提供安全空值或无秘密示例，不复制旧 `.env`：

```dotenv
APP_ENV=development
DATABASE_URL=sqlite:///./data/city_quest.sqlite3
LOG_LEVEL=INFO

PLACES_PROVIDER=none
ROUTING_PROVIDER=none
KNOWLEDGE_PROVIDER=none
LLM_PROVIDER=none

# 用户确认高德并进入 Provider 接入阶段后本地填写
AMAP_WEB_SERVICE_KEY=

# 选择 OpenAI/兼容服务并启用模型调用后本地填写
OPENAI_API_KEY=
OPENAI_MODEL=
OPENAI_BASE_URL=
```

变量名以 Phase B 实际 Settings schema 为准。`.env`、密钥和 City Quest SQLite 全部由 `.gitignore` 排除。密钥不进前端、日志、SQLite、manifest 或测试输出。

## 未配置与测试要求

- 未配置 Provider 的真实调用返回稳定错误码，不返回 Mock 成功结果。
- 仅测试通过依赖注入使用 Mock，并明确标记 `is_mock=true`/`source_type=demo`。
- 无 POI Key 时无线上地点发现；无 Route Key 时不生成距离/ETA；无 Knowledge Search 时明确资料不足；LLM 未配置时报告能力不可用。
- Contract tests 覆盖 provider capability、参数 schema、超时、限速、401/403、无结果、非法 payload 和未配置错误。
- 坐标转换使用经过审查的确定性地理库/算法，单独测试 WGS84、GCJ02、BD09 及转换来源/目标声明。

## 密钥计划

自动化测试使用明确标记的 Mock Provider，不需要付费 API Key。真实运行时，在根目录 `.env` 配置 Places、Routing 和 LLM Provider。浏览器 JS API Key 与服务端 Web Service Key 分开保管，具体变量名见 `frontend/.env.example` 和根目录 `.env.example`。2026-12-16 实际 POI、路线、模型调用结果及未通过的地图 UI 状态见 `docs/REAL_PROVIDER_ACCEPTANCE_REPORT.md`。测试 Mock 结果不构成线上验收。

### Phase E2 高德步行路线核对记录

- 官方文档标题：路径规划（基础 API 文档 / Web 服务 API）。
- 官方文档：https://lbs.amap.com/api/webservice/guide/api/direction
- 核对日期：2026-12-15。
- 请求：HTTP GET `https://restapi.amap.com/v3/direction/walking`。`key`、`origin`、`destination` 必填。`origin` 和 `destination` 使用 `longitude,latitude` 格式，坐标小数不超过 6 位。Adapter 发送 `extensions=all` 与 `output=JSON`，以取得完整路径和分段字段。
- 限制：官方页面说明步行路径规划最大支持 100 km。步行专用参数中策略 `3` 的说明限于 5 km，Adapter 不发送该可选策略，使用 API 默认步行规划。
- 返回：顶层 `status`、`info`、`infocode`、`route`；首条 `route.paths[]` 提供总 `distance`（米）、`duration`（秒）和 `steps[]`。每个 step 的 `instruction`、`road`、`orientation`、`distance`、`duration`、`polyline` 按官方结构解析。`polyline` 格式为 `经度,纬度;经度,纬度`。
- 坐标：高德 Web 服务使用 GCJ-02。输入 WGS84/BD-09 通过已存在的 `CoordinateTransformer` 转为 GCJ-02，输出 polyline 坐标显式标记 GCJ-02。
- 权限：需要高德开放平台的 Web 服务 API Key。无 Key 时应用仍能启动，路线调用返回 `provider_not_configured`。

LLM 调用策略由以下安全默认控制：`CITYQUEST_LLM_TIMEOUT_SECONDS=30`、`CITYQUEST_LLM_MAX_RETRIES=1`、`CITYQUEST_LLM_RETRY_BACKOFF_SECONDS=0.25`。SDK retries 固定为 0，重试只由 Adapter 的有界策略执行。调用记录包含模型、供应商请求 ID、耗时、尝试数和 token 数，不记录 prompt 或密钥。
