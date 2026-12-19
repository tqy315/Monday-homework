# Phase E2 补充复核：高德步行路线 API 版本

## 范围与结论

本复核只比较高德官方 Web 服务 V3 步行路线接口与路径规划 2.0 V5 步行路线接口，并检查其与当前 E2 `RouteResponse` / E1 `RouteSegment` 的契合度。核对日期为 **2026-12-15**。本次没有修改 Provider、配置、模型或测试，也没有开始 E3。

结论是 V5 更适合作为 CITY QUEST 后续新功能的目标接口，因为它是官方较新的路径规划 2.0 文档，且当前产品仍在开发期。官方站点同时保留 V3 与 V5 文档，本次没有找到 V3 已弃用或下线的公告。因此这是一项面向后续维护的技术选择，不代表 V3 当前不可用或已失去官方支持。建议保留已验证的 V3 Adapter 和测试，在单独批准后新增 V5 Adapter/契约，再通过配置选择版本；迁移验收后再决定是否退役 V3。

当前环境未配置 `CITYQUEST_AMAP_WEB_SERVICE_KEY`。本次没有发起真实路线 API 请求，线上权限、配额和实际响应仍未验证。

## 官方文档与状态

| 接口 | 官方文档与页面标注 | 当前核实结果 |
|---|---|---|
| V3 路径规划 | [路径规划-基础 API 文档](https://lbs.amap.com/api/webservice/guide/api/direction)，页面最后更新时间 2026-02-02 | 官方文档仍公开，描述步行规划，最大支持 100 km。本次未发现弃用或下线公告。 |
| V5 路径规划 2.0 | [路径规划 2.0-基础 API 文档](https://lbs.amap.com/api/webservice/guide/api/newroute)，页面最后更新时间 2026-06-17 | 官方文档仍公开，列出步行路线规划及 `GET /v5/direction/walking`。属于更新的 2.0 接口文档。 |
| 坐标转换 | [坐标转换-基础 API 文档](https://lbs.amap.com/api/webservice/guide/api/convert)，页面最后更新时间 2026-02-02 | 文档将 `autonavi` 列为高德坐标且不转换，并将 GPS、百度等列为需要转换的非高德坐标。 |
| 调用限制 | [流量限制说明](https://lbs.amap.com/api/webservice/guide/tools/flowlevel)，页面最后更新时间 2024-07-15 | 基础服务配额需查看官方配额说明；QPS 需在开放平台控制台的流量分析/配额管理查看。该页面未给出可用于比较 V3/V5 的固定 QPS 数值。 |

官方文档的存在和更新时间只能证明本次访问时文档仍公开，不能单独作为服务生命周期承诺。V3 文档仍给出有效接口、参数及步行能力，当前实现有正式文档依据。

## 路线能力与字段对照

| 内容 | V3 当前实现 | V5 路径规划 2.0 | 对现有契约的影响 |
|---|---|---|---|
| 请求 | `GET /v3/direction/walking`，发送 `key`、`origin`、`destination`、`extensions=all`、`output=JSON` | `GET /v5/direction/walking`，发送 `key`、`origin`、`destination`、`output=JSON`；步行端点文档还列出可选 `isindoor`、`alternative_route`、POI ID 等 | 输入 DTO 无须变化。V5 不使用 V3 的 `extensions=all`，而使用 `show_fields` 控制可选返回字段。 |
| 坐标格式 | `longitude,latitude` | `longitude,latitude`，经纬度小数最多 6 位 | 现有经度在前、六位小数的序列化方式可复用。两个接口均应在发送前转换为 GCJ-02。 |
| 总距离 | `route.paths[].distance`，米 | `route.paths[].distance`，米 | 可映射到现有 `distance_m`。 |
| 总耗时 | `route.paths[].duration`，秒 | 在 `show_fields` 请求 `cost` 后，由 `paths[].cost.duration` 提供。官方说明此耗时包含方案总耗时及分段耗时，单位秒 | 解析层级变化，不能继续要求 `paths[].duration`。 |
| 步骤字段 | `steps[].instruction`、`road`、`distance`、`duration` | 基础字段为 `steps[].instruction`、`road_name`、`step_distance`；请求 `cost` 后读取分段耗时 | `road` → `road_name`，`distance` → `step_distance`，耗时从可选 `cost.duration` 结构归一化。 |
| 路线几何 | `steps[].polyline`，V3 文档格式为 `longitude,latitude;longitude,latitude` | 请求 `show_fields=polyline` 后，V5 文档说明可返回分路段坐标点串 | V5 几何字段仍属于分段路线数据，可用于构造已有总几何和 `RouteStep.geometry`，但分隔符说明存在文档差异，必须用官方完整响应样例或真实响应确认后再写解析器。 |
| 可选字段控制 | `extensions=all` 获取完整路线与分段字段 | 官方说明未设置 `show_fields` 时只返回基础信息。应显式请求 `show_fields=cost,polyline` | 忘记设置会缺少 E2 必需的耗时和几何。 |

V5 官方步行文档将 `cost` 描述为返回方案时间/费用的对象，并将 `duration` 描述为包括方案总耗时和分段耗时。其路线结构仍使用 `route.paths[].steps[]`。V5 步行页面对 `polyline` 的描述写为“两点间用逗号分隔”，而同页其他路线章节对点串分隔符的描述并不一致，V3 文档则明确写出分号分隔点。由于分隔格式决定坐标解析正确性，迁移时不得把 V3 解析规则直接套用到 V5。应先取得该步行接口官方响应样例，或执行无密钥泄漏的真实响应验证，再固定 V5 JSON 契约测试。

`show_fields` 多字段以逗号分隔，故路线服务请求至少需要 `show_fields=cost,polyline`。目前的 E2 DTO 有路线总距离、总耗时、顺序步骤、分段距离/耗时、分段几何、总几何状态、GCJ-02 标记和 Provider 来源字段，可以承载规范化后的 V5 结果。无需因此修改 E1 ORM 或 `RouteSegment`。但 V5 某些可选子字段若服务端不返回，Adapter 应沿用已有的缺失几何处理约定，不能补造路线点。

## 坐标系兼容性

V5 的请求仍要求经度在前、纬度在后，最多 6 位小数。高德坐标转换文档将 `autonavi` 作为高德坐标系，且说明 GPS 与百度坐标需转换到高德坐标。因此现有 Phase D `CoordinateTransformer` 对 WGS84、GCJ-02、BD-09 的转换边界适用于 V5 请求：统一将输入坐标规范化为 GCJ-02，解析出的高德路线点标记 GCJ-02。V5 并不要求另建一套坐标转换模块。

官方 V5 路线页面的请求说明没有单独列出坐标系名称；V5 与 V3 使用同一高德 Web 服务平台和坐标格式。迁移实施时应继续遵循高德服务的 GCJ-02 约定，并保留坐标系显式标记与转换测试。

## Key、权限与调用限制

- V3 和 V5 文档均要求申请高德开放平台 **Web 服务 API 类型 Key**。V5 文档没有显示另一个专用 Key 类别。本项目现有 `CITYQUEST_AMAP_WEB_SERVICE_KEY` 配置形态可继续使用，实际启用前仍应在控制台确认 Key 对应应用和服务权限。
- 高德的流量限制说明将基础服务配额与 QPS 配额分别指向定价/基础服务配额说明和控制台配额管理。不能仅凭公开流量说明推定两接口有相同或不同的固定限额。当前已有的本地分钟/每日预算和并发限制仍应保留，它们不能替代账户侧配额。
- V3 步行文档明确最大路线距离为 100 km。V5 步行页面本次核对未显示相同的距离上限，不应假设 V5 继承该限制或可无限距离请求。V5 接入前应检查其当前完整文档和实际账户约束，并由应用保留合理输入边界。
- 无 Key 时现有配置可启动。当前设置检查结果为 `amap_key_configured=false`，故未进行线上调用。

## 建议的最小迁移方案

1. 暂时保留当前 `AmapWalkingRoutingProvider`、`/v3/direction/walking` 及现有 V3 Mock 测试，作为已验证行为基线。
2. 在单独批准的迁移工作中新增 V5 适配，或以一个明确的 Provider 版本配置选择 V3/V5。不要悄悄替换当前端点。
3. V5 请求改为 `/v5/direction/walking`，移除 `extensions=all`，增加 `show_fields=cost,polyline`，并按官方参数规则保留 `output=JSON`。输入点继续先经现有坐标转换器归一为 GCJ-02。
4. 只在 V5 Adapter 内归一化响应字段：总距离读取 `paths[].distance`；总耗时读取 `paths[].cost.duration`；步骤道路名读取 `road_name`；步骤距离读取 `step_distance`；分段耗时按 V5 `cost.duration` 响应层级读取；分段 polyline 解析为 GCJ-02 点后构造既有 `RouteResponse`。
5. 为 V5 添加明确标注 Mock 的独立请求/响应契约测试，覆盖 `show_fields`、耗时层级、步骤字段、路线顺序、几何格式和缺失可选字段。保留 V3 测试，确保两版契约互不污染。若未获得真实 V5 响应，报告中继续标记线上结构未验证。
6. 复用现有错误分类、超时、有界重试、调用预算、日志脱敏、Request ID 和 E1 映射。Provider 仅返回路线 DTO，不写行程数据库。

### 迁移成本与兼容风险

实现成本为小到中等，主要集中在 Adapter 请求参数与 V5 响应解析，以及一组新的契约测试。API 层、`RouteRequest`、统一 `RouteResponse`、坐标转换服务、调用记录机制和 E1 RouteSegment 无需设计重做。

主要兼容风险在响应合同而非领域模型：V5 将可选耗时放入 `cost`，分段字段重命名，并将 geometry 改为受 `show_fields` 控制；遗漏字段选择会导致当前 Adapter 无法构造有效路线。V5 官方步行文档对 polyline 点分隔符的文字需要通过官方样例或真实响应进一步确认。V5 文档未明确复述 V3 的 100 km 步行限制。迁移时应保留显式 Provider 版本选择，避免部署中无验证切换。

## 验收状态

- 官方 V3、V5、坐标转换与调用限制页面已于 2026-12-15 实际读取。
- 当前 Key 配置状态检查为未配置；未发送真实 API 请求。
- 本次只新增本补充报告。Provider、数据模型、测试和 E1/E2 运行行为均未修改。
- 本复核不包含 E3，不触发下一阶段工作。
