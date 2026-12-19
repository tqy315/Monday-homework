# Phase D3 完成报告

## 实现内容

- `DiscoveryService` 使用 WGS84 Geodesic 距离判断移动，默认移动阈值 150 米、搜索冷却 30 秒、搜索半径 800 米、每次最多 20 个结果。
- Service 对 SQLite 读回的无时区时间按 UTC 规范化，避免冷却计算受数据库驱动差异影响。
- 默认搜索类别为风景名胜、博物馆和公园，避免向高德发出没有 `keywords`/`types` 的非法周边请求。调用方可以提供自己的类别或关键词。
- 每次实际搜索持久化 `PlaceDiscoveryBatch` 和 `DiscoverySessionState`。Canonical Place 继续由 Place Service 处理坐标归一化、来源和 Provider ID 去重。
- 同一 exploration 不会重复写入同一 Place。Discovery 状态与行程状态分离，只有显式 `update_status(..., SELECTED)` 才会进入 selected，D3 没有自动行程写入路径。
- 新增 `discover_nearby_places` Tool Registry 工具，具备 Pydantic 参数/结果 Schema、`places:discover` 权限、超时和执行记录。
- 新增 `DiscoveryAgent` 与 `DiscoveryWorkflow`。Workflow 先通过 Registry 调用确定性 Service，再将工具证据交给 Agent 解释和筛选。Agent 输出中的未知 Place ID 会被剔除。
- 新增 `discovery_agent.md` Skill，约束 Agent 只能依据工具证据，不得制造地点事实。

## 实际执行流程

位置 → Discovery Tool Registry 权限/参数校验 → DiscoveryService 阈值与冷却 → Places Provider → Place/Discovery 持久化与去重 → DiscoveryAgent 结构化解释/筛选。

Provider 无 Key 时流程在 Provider 边界返回 `provider_not_configured`，不会生成候选。测试中的地点和 LLM 均明确标记为 Mock。

## 长沙六个候选地点

五一广场、太平老街、天心阁、橘子洲、岳麓山、湖南博物院没有被代码或数据库预置。由于本环境没有高德 Key，本阶段没有把记忆中的坐标、地址、开放时间或票价当作事实。待配置真实 Key 后，使用 D2 关键词搜索逐个取得 Provider ID、GCJ-02 坐标、地址和返回时间，再经 Place Service 验证后才可保存。

## 测试

`tests/integration/test_discovery.py` 实际验证了首次触发、150 米阈值、30 秒冷却、缓存/重复抑制、discovered/selected 分离、无 Key 错误，以及 Agent 通过 Tool Registry 调用 Service。D3 专项结果为 **4 passed，0 failed**。
