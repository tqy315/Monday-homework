# Phase D1 完成报告

## 实现

- 新增 `CoordinateSystem`、不可变 `GeoPoint` 和基于经纬度 WGS84 Geodesic 距离测量的领域基础。
- 支持 WGS84、GCJ-02、BD-09 的六种方向转换，使用 `coordtransform==0.2.1` 中经审查的实现；未重写简化偏移公式。
- 新增 Place/POI 数据模型，含城市、分类、规范化名称/地址、nullable 坐标和坐标系、Provider、来源、验证状态、geofence 默认值、创建/更新时间。
- Place 坐标按 WGS84 规范存储，同时记录 Provider 原始坐标系、转换库及其版本。
- 新增 `place_provider_identities` 表，使一个内部 Place 可映射多个 Provider ID；provider + provider ID 具有复合主键。
- 新增 Place Repository 与 Service，提供持久化读/建、Provider ID 查找、名称/地址规范化及复合去重。去重按同 Provider ID、同城市同名/同地址，或名称相似且 WGS84 Geodesic 距离不超过配置阈值判断。名字相同但城市不同或坐标相距较远不会合并。
- Alembic revision `20261216_0002` 新建 `places` 与 `place_provider_identities`。未导入任何长沙种子或真实地点数据。

## 坐标验证依据

转换依赖及版本固定为 PyPI `coordtransform==0.2.1`。转换控制点来自该包公开实现对应的坐标转换标准测试点：WGS84 `(116.404, 39.915)` 转换结果为 GCJ-02 `(116.41024449916938, 39.91640428150164)`、BD-09 `(116.41662724378733, 39.922699552216216)`。运行时结果与控制点小数精度吻合。

长沙测试点 `(112.9388, 28.2282)` 对 WGS84→GCJ02→WGS84、WGS84→BD09→WGS84 以及三系互转往返均小于 2 米。该误差边界适用于当前库版本和测试点，不意味着所有坐标/地区都有独立测绘保证。转换前校验有限数值和经纬度范围。中国范围外的库定义行为为坐标数值不偏移，但目标系标记仍按请求变换。

## Phase D1 验收

命令：`uv run pytest tests/unit/test_coordinates.py tests/integration/test_places.py tests/integration/test_migrations.py -q`

结果：**10 passed，0 failed**。覆盖控制点、长沙往返精度、海外身份转换、边界/缺坐标系校验、地点写读、provider identity/地址去重、多城市/远距离异名保护、迁移表与唯一 Provider ID 映射。

没有运行任何外部地图 API，也没有新增 Mock/长沙地点数据。
