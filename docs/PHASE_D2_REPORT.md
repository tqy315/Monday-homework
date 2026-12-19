# Phase D2 完成报告

## 实现内容

- 建立统一 `PlacesProvider` Protocol，覆盖关键词搜索、周边搜索和 Provider ID 详情查询。
- 实现 `AmapPlacesProvider`，对接官方文档中的 `/v3/place/text`、`/v3/place/around` 和 `/v3/place/detail`。
- 通过 `CoordinateTransformer` 将业务坐标转换为高德要求的 GCJ-02，并按经度在前、纬度在后的格式发送。
- 限制分页 `offset <= 25`，验证关键词、城市、半径、类别、Provider ID 和返回 POI 字段。
- 实现 HTTP 超时、有限重试、并发限制、每分钟/每日本地预算和脱敏调用记录。
- 将高德 `infocode`、HTTP 异常、超时和非法响应映射为稳定 `ProviderError`。
- Key 从 `CITYQUEST_AMAP_WEB_SERVICE_KEY` 读取，缺少 Key 时调用明确返回 `provider_not_configured`，启动不失败。

## 文档依据

- [AMap Web Service POI 搜索说明](https://lbs.amap.com/api/webservice/guide/api-advanced/search)
- [AMap Web Service 坐标转换说明](https://lbs.amap.com/api/webservice/guide/api/convert)
- [AMap 错误码说明](https://lbs.amap.com/api/webservice/guide/tools/info)
- [AMap 流量限制说明](https://lbs.amap.com/api/webservice/guide/tools/flowlevel)

代码中同时保留对应官方文档链接常量，便于运行审计。

## 实际调用和测试

当前环境没有 `CITYQUEST_AMAP_WEB_SERVICE_KEY`，因此没有发起线上高德请求，也没有生成或写入长沙真实 POI。无 Key 调用测试得到 `provider_not_configured`。

HTTPX `MockTransport` 覆盖了请求路径和参数、GCJ-02 转换、响应标准化、详情查询、错误码、超时重试、非法位置过滤和配额拒绝。Mock 响应属于测试数据，结果带 `is_mock`/`source_type=demo` 语义，不能代表高德线上数据。

专项命令 `uv run pytest tests/unit/test_amap_provider.py tests/unit/test_coordinates.py tests/integration/test_places.py tests/integration/test_migrations.py -q` 的结果为 **22 passed，0 failed**。
