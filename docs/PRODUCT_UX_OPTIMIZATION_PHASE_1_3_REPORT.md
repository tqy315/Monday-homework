# CITY QUEST 产品体验优化 Phase 1.3 报告

完成日期：2026-12-19（Asia/Shanghai）

## 最终结论：部分通过

代码修复和自动化验证已完成。真实浏览器没有执行，真实 AMap 配额也没有重新调用，因此不能结论为真实端到端全部通过。

## 一、搜索结果收藏失败

### 根因

搜索结果通过 `PlaceSearchService` 已经写入规范 `Place`，但搜索结果没有经过附近 Discovery 流程，所以当前探索会话中没有对应的 `PlaceDiscovery`。收藏接口原先只按 `(exploration_id, place_id)` 查找已有发现记录，找不到就返回 `Place has not been discovered in this exploration`。附近发现地点能收藏，搜索结果不能收藏，原因是两条数据流只在收藏写入前没有衔接。

### 修改前后的数据流

修改前：

```text
搜索 Provider -> 规范 Place
附近发现 Provider -> PlaceDiscovery
收藏 -> 只查 PlaceDiscovery -> 搜索结果 404
```

修改后：

```text
搜索 Provider -> 规范 Place
收藏请求 -> 校验探索会话、Place 存在、Place 城市一致
          -> 缺少 PlaceDiscovery 时原子创建 search_result 发现记录
          -> is_saved=true
```

`PlaceDiscovery.status` 继续保存 `discovered/viewed/selected/dismissed` 生命周期。收藏只写 `is_saved`，不会覆盖发现状态。重复收藏仍然幂等，取消收藏只把 `is_saved` 设为 false。

没有坐标的 Place 会返回明确的 422。其他城市的 Place 返回 422，不存在或非活动 Place 返回 404。没有通过收藏接口扩大任意城市或任意内部 Place 的访问范围。

### 修改文件

- `city_quest/services/exploration_catalog.py` 在收藏时补建合法搜索结果的 `PlaceDiscovery`。
- `tests/integration/test_frontend_api.py` 增加搜索结果直接收藏、取消和收藏列表验证。

Phase 1.2 的 `is_saved` Migration 已复用，没有新增数据库 Migration。

## 二、路线 Tool 两次调用诊断

### 只读根因

Route Agent 的多日规划按每一天的相邻 stop 对调用一次 walking route。对于三处地点，正常需要两条路线段，因此两次 `calculate_walking_route` 调用本身不代表重复请求。调用发生在 `RouteAgent.plan_multiday()` 的相邻 stop 循环内。一次成功、下一次因 AMap 配额耗尽失败，符合两条不同路线段的执行顺序。

当前路线计算没有发现项目层重试与 Agent 自主重试叠加。Tool Registry 只执行一次具体调用，现有 Provider 自己遵守有界重试。没有为了本阶段而去重不同路线段，也没有修改 Provider 重试策略。

### 原有证据缺口

成功的路线结果实际已经进入 `RouteSegmentSpec`，其中包含距离、耗时、几何和 Provider。但 Route Agent 返回给 Super Agent 的 `route_evidence` 只有按天汇总的数据，缺少每个路线段的起终点和 Tool invocation ID。Critic 因此只能看到路线汇总和 Tool 事件，无法把某条成功调用映射到具体 itinerary stop pair。第二条调用失败后，完整路线证据不满足要求，Route Critic 和 Workflow Critic 拒绝候选是正确行为。

### 修复

每次成功路线段现在保存以下结构化证据：

- `from_place_id`
- `to_place_id`
- `tool_name`
- `tool_invocation_id`
- `status=succeeded`
- `provider_name`
- `distance_m`
- `duration_s`
- `geometry_points`
- `is_mock`

该证据通过 Route Agent child result 的 `route_legs` 传入 Loop execution result，并在 Super Agent 的安全决策上下文中保留。现有 `route_evidence` 日汇总仍然保留。失败调用不会被加入成功路线证据，也不会伪造距离、耗时或 geometry。

`RouteAgent.plan_addition()` 也会将成功 Tool 记录按路线段顺序关联到 `route_legs`。Tool invocation 的真实记录仍来自 Tool Registry，未新增另一套调用记录。

### 修改文件

- `city_quest/agents/routes.py` 保存每条路线段的 Tool invocation 和 Provider 结果映射。
- `city_quest/agents/trip_planning.py` 将逐段 `route_legs` 放入 Route Agent child result。
- `city_quest/agents/orchestrator.py` 在安全 trace 和决策结果中保留 `route_legs`。
- `tests/integration/test_ai_trip_planning.py` 验证路线段包含起点、终点和 Tool invocation ID。

没有修改 Agent Loop、8 轮上限、90 秒 deadline、LLM timeout、Provider 重试或 Critic 规则。

## 三、Provider 配额失败行为

真实 AMap 配额仍不可用时，本阶段没有再次发送真实路线请求。现有失败关闭保持不变：Route Agent 抛出 Provider 错误，Route Critic/Workflow Critic 不批准，活动行程不变，也不会创建虚假候选。

前端统一错误映射已覆盖：

- `rate_limited` 显示“路线服务配额暂时不可用，地点尚未加入候选行程。”
- `provider_timeout` 显示路线服务响应超时。
- `provider_unavailable` 显示路线服务暂时不可用。
- `invalid_provider_response` 显示路线服务返回格式异常。
- `tool_execution_failed` 保留工具失败语义。

加入按钮在请求期间保持禁用。失败时不显示成功反馈，不修改活动行程，不自动接受候选，用户可以再次主动发起操作。

## 四、测试结果

- 定向测试 `uv run pytest tests/integration/test_frontend_api.py tests/integration/test_ai_trip_planning.py tests/integration/test_route_workflow.py tests/integration/test_discovery.py -q`：**34 passed**。
- 全量 `uv run pytest -q`：**181 passed**。
- `npm run check`：通过。
- `npm run build`：通过。
- `uv run python -m compileall -q city_quest`：通过。
- `uv run pytest tests/integration/test_migrations.py -q`：**2 passed**。
- 临时数据库 Migration 与 `alembic check`：通过。

测试使用临时 SQLite 和明确标记的 Mock Provider，没有调用真实 LLM、AMap POI 或 AMap Walking Route。真实 Provider 配额错误没有被模拟成成功。

## 五、真实浏览器和 Provider 验收

当前环境没有浏览器自动化工具，本阶段没有执行真实点击验收。以下流程仍需人工检查：

1. 从搜索结果点击空心书签，确认当前探索会话成功收藏。
2. 打开收藏页，确认搜索地点出现。
3. 取消收藏，确认收藏页立即移除且发现状态保留。
4. 从行程页搜索并加入地点，观察 Provider 成功时候选生成。
5. 观察 Provider 配额失败时显示配额提示、按钮恢复、活动行程保持不变。
6. 打开 Agent 页面，核对每条成功路线的起点、终点和 `tool_invocation_id`。

本阶段没有真实 Provider 成功验证，不能声称路线真实成功或候选真实生成。

## 六、未解决问题和风险

- 真实 AMap 配额仍需恢复后才能做一次短路线验证。
- 浏览器交互未执行。
- 当前正式数据库是否已应用 `20261219_0010` 仍需按 Phase 1.2 的备份和迁移步骤处理。正式数据库没有被本轮修改。
- `route_legs` 已进入 Agent Loop trace 和 child result，但 Critic 当前仍主要通过 Route Critic 的完整 `RouteSegmentSpec` 校验路线真实性。后续真实请求应同时核对两类证据的一致性。

## 影响范围

没有修改 Super Agent、Agent Loop、Discovery Agent、Route Agent 的职责边界、WorkflowCriticAgent、RouteCritic、Tool Registry、MCP、Skills、Provider 核心实现、GPS、Demo、Trail、ArrivalEvent 或 AI 景点解释边界。没有新增 Migration，没有修改正式 `.env` 或正式数据库。

本阶段结论为 **部分通过**。
