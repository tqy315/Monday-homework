# CITY QUEST 产品体验优化 Phase 1.1 报告

完成日期：2026-12-19（Asia/Shanghai）

## 最终结论：部分通过

代码和自动化验证已完成。收藏状态已与发现状态分离，搜索结果会按当前行程城市写入规范 Place，HTTP 业务错误不会再被误报成网络连接失败，行程地点缺失时不向普通用户展示 UUID。当前环境没有浏览器自动化工具，因此没有完成任务要求的真实浏览器逐项验收，不能结论为全部通过。

没有调用真实 LLM、Provider POI 或 Walking Route。没有修改正式数据库。当前正式 SQLite 只读检查结果为 39 条 `discovered`，0 条旧 `saved`，Alembic revision 仍为 `20261216_0009`。新增 Migration 已在临时数据库验证，但尚未应用到正式数据库。

## 问题一：收藏状态语义

### 根因

原实现把收藏直接写入 `PlaceDiscovery.status = "saved"`。这会覆盖 `discovered`、`viewed` 或 `selected` 的发现生命周期，取消收藏时又固定写回 `discovered`。收藏语义和发现语义共用一个字段，无法保证状态独立。第一阶段前端虽然请求 `?status=saved`，但运行中的旧后端仍将该参数解释为普通状态查询，返回了 `discovered` 记录。这解释了截图中收藏页显示大量未主动收藏地点的现象。

正式数据库只读检查显示当前没有 `saved` 记录，39 条记录全部是 `discovered`。报告没有把这些记录擅自认定为污染，也没有修改正式数据。

### 修复

- `PlaceDiscovery` 新增 `is_saved`，收藏和发现状态分开保存。
- 新 Migration `20261219_0010` 将历史 `status='saved'` 记录转为 `is_saved=true, status='discovered'`。该迁移只在应用到目标数据库时执行，当前正式数据库未执行。
- 收藏列表 `?status=saved` 现在由后端按 `is_saved=true` 过滤。
- 收藏和取消收藏只更新 `is_saved`，会保留原来的 `selected`、`viewed` 或 `discovered` 状态。
- 收藏页只显示服务端返回且 `is_saved=true` 的记录。取消收藏会立即从列表移除。
- 页面不再重复显示“已收藏”状态标签，只使用实心书签图标表达收藏状态。

### 修改文件

`city_quest/db/models/place.py`、`alembic/versions/20261219_0010_discovery_saved_state.py`、`city_quest/domain/catalog.py`、`city_quest/repositories/discovery.py`、`city_quest/services/exploration_catalog.py`、`city_quest/api/explorations.py`、`frontend/src/api/types.ts`、`frontend/src/pages/CollectionPage.tsx`、`frontend/src/pages/ExplorePage.tsx`、`frontend/src/pages/PlacePage.tsx`。

## 问题二：搜索结果加入候选失败

### 根因

地点搜索服务本身会调用 Provider 并通过 `PlaceService.upsert()` 持久化规范 Place。失败发生在前端请求城市合同不一致。前端 `searchPlaces()` 固定发送 `city_id="changsha"`，而行程修订接口按 `planning_request.destination_city_id` 查询城市 Place。搜索结果可能因此属于错误城市，后端按设计拒绝并返回 `Every manually added stop must be an existing city Place from search or discovery.`。

### 修复

- 搜索使用当前行程的 `destination_city_id`，没有行程时使用探索会话城市，最后才回退到 `changsha`。
- 搜索显示城市使用当前行程目的地，避免只显示默认长沙造成误导。
- 保留现有 Place upsert、城市校验、去重、候选版本和 `state_revision` 检查。
- 普通探索没有有效行程上下文时仍不显示加入候选。
- 已有候选时继续以最新候选 `daily_plan` 创建替代候选，不覆盖活动版本或旧候选。
- 加入失败时显示可理解的提示，不显示后端内部异常文本作为成功反馈。

新增测试验证搜索结果被写入请求的规范城市，而不是固定写入 `changsha`。

## 问题三：行程页“无法连接服务”

### 调查结果

当前本机后端 `127.0.0.1:8000` 可访问，`/health/ready` 返回 HTTP 200。前端 `127.0.0.1:5173` 也可访问。Vite 配置没有开发代理，前端使用 `VITE_API_BASE_URL`，缺省值是 `http://127.0.0.1:8000`。截图中的提示不能由当前代码检查单独证明是后端未启动。

原 API Client 已先处理 HTTP 非 2xx 响应，并读取统一错误体。调整后只把浏览器 Fetch 的 `TypeError` 归类为网络连接错误，AbortError 继续显示超时，其他异常显示一般请求失败。服务端 4xx/5xx 的业务错误码和消息仍然保留。没有增加自动重试，也没有改变 AI 规划超时预算。

AI 生成按钮仍由页面 `loading` 状态阻止重复提交，并在 `finally` 路径恢复状态。

## 问题四：行程编辑器地点名称

### 根因

前端名称解析在规范 Place 不在当前缓存时回退到 stop ID。后端快照已经加入 `place_name`，但缺失关联时返回的文案包含完整 UUID，普通页面直接显示该文案。

### 修复

- 活动版本、候选版本和路线页优先使用规范 Place 名称或快照 `place_name`。
- 真实关联缺失时统一显示“地点资料暂缺”，不暴露内部 UUID。
- 没有修改 Place ID、外键或候选业务规则。
- 新增集成断言，确认快照中的 stop 名称来自规范 Place。

## 验证结果

- 定向测试 `uv run pytest tests/integration/test_discovery.py tests/integration/test_places.py tests/integration/test_frontend_api.py tests/integration/test_itineraries.py -q`：**28 passed**。
- 全量 pytest：**180 passed**。
- 前端 Node workflow snapshot 测试：**2 passed**。
- `npm run check`：通过。
- `npm run build`：通过。
- `uv run python -m compileall -q city_quest`：通过。
- 临时 SQLite 执行 `alembic upgrade head` 与 `alembic check`：通过，输出 `No new upgrade operations detected.`

自动化测试包含普通发现不进入收藏、真实收藏进入收藏、取消收藏保留发现状态、搜索结果规范城市写入、健康接口和现有候选流程回归。测试使用临时数据库和明确的测试 Provider，没有调用真实 Provider。

## 真实浏览器验收

未完成。当前环境没有可用浏览器自动化工具，不能声称已实际点击验证以下流程：收藏页展示、搜索后收藏/取消收藏、从行程进入探索并加入候选、已有候选时再次加入、返回行程后的名称、AI 规划真实请求和候选接受/拒绝。

本地服务进程确实在运行并返回健康检查 200，但端口上的旧进程在本轮修改前启动，曾返回旧的收藏筛选行为。应用新代码前需要先按项目启动方式重启后端，并在不修改正式数据库的前提下应用 `20261219_0010` Migration。正式数据库当前没有执行该 Migration。

## 影响范围

- 没有修改 Super Agent、Agent Loop、Discovery Agent、Route Agent、WorkflowCriticAgent、RouteCritic、Tool Registry、MCP、Skills 或 Provider Adapter 核心逻辑。
- 没有修改 AI 初始旅行规划、候选接受/拒绝、GPS、Demo、轨迹和到达检测。
- 新增了一个必要的数据库 Migration 来承载独立收藏语义。正式数据库未修改。
- 没有调用真实模型或真实地图 Provider。
- AI 景点解释入口和其当前不可用状态没有被虚报或删除。

## 尚未解决的问题

- 真实浏览器交互尚未验收。
- 正式运行环境需要在维护窗口应用 `20261219_0010` Migration，并重启后端进程加载新代码。根据用户限制，本轮没有自动执行。
- 当前项目仍没有已接入的 AI 景点解释 API 或服务。

本阶段结论为 **部分通过**。自动化和代码层修复已完成，真实浏览器验收和正式数据库 Migration 仍待人工安排。
