# CITY QUEST 产品体验优化 Phase 1.2 报告

完成日期：2026-12-19（Asia/Shanghai）

## 结论分类

- **代码完成**：完成收藏闭环、Provider 失败提示、编辑退出控制和顶部占位入口清理。
- **自动化通过**：全量 pytest 180 passed，前端检查和构建通过。
- **真实浏览器通过**：未执行。当前环境没有浏览器自动化工具。
- **真实 Provider 通过**：未执行。本阶段没有调用真实 LLM、AMap POI 或 Walking Route Provider。

因此本阶段结论为 **部分通过**。代码和自动化验证完成，真实浏览器和真实 Provider 验收仍待人工执行。

## 一、收藏闭环

### 调查结果和根因

Phase 1.1 只读检查确认正式 SQLite 中有 39 条 `discovered`，0 条旧 `saved`。之前运行中的后端进程仍然是旧代码，曾把 `?status=saved` 返回为普通发现记录。另一个数据模型问题是收藏和发现状态原来共用 `PlaceDiscovery.status`，取消收藏会覆盖 `selected` 或 `viewed` 等发现状态。

### 修复后的数据流

用户在探索页或地点详情点击书签后，请求 `PATCH /api/v1/explorations/{session_id}/discoveries/{place_id}/saved`。服务端只更新 `PlaceDiscovery.is_saved`，保留 `status`。收藏页请求 `GET /api/v1/explorations/{session_id}/discoveries?status=saved`，服务端通过 `is_saved=true` 过滤。页面仅展示返回的真实收藏记录，取消收藏成功后立即从列表移除。

未收藏使用空心书签，已收藏使用实心书签。探索列表不再显示 `saved` 文本标签。收藏页不再重复显示“已收藏”状态标签。

### Migration 状态

新增 `alembic/versions/20261219_0010_discovery_saved_state.py`。它新增 `place_discoveries.is_saved`，并将历史 `status='saved'` 转换为 `is_saved=true, status='discovered'`。临时数据库已执行并通过 `alembic check`。正式数据库当前仍是 revision `20261216_0009`，本轮没有执行正式迁移、没有删除或重建数据。

正式环境执行前应先备份，然后在项目目录运行：

```powershell
uv run alembic upgrade head
```

应用服务重启方式：

```powershell
./start-city-quest.ps1 -SkipBrowser
```

验证方式：

```powershell
uv run alembic current
Invoke-WebRequest http://127.0.0.1:8000/health/ready
```

只读 SQL 检查收藏记录：

```sql
SELECT place_id, status, is_saved
FROM place_discoveries
WHERE is_saved = 1;
```

## 二、搜索地点加入行程

### 调用链

探索页搜索 → `POST /api/v1/places/search` → Provider 结果通过 `PlaceSearchService.persist_results()` 写入规范 Place → 前端使用当前行程 `destination_city_id` → `POST /api/v1/itineraries/{itinerary_id}/places/{place_id}/proposal` 或现有手动候选修订接口 → Route Agent → 真实路线 Tool → Route Critic 和 Workflow Critic → 候选版本。

搜索不会直接伪造 Place ID。加入请求会重新读取当前 itinerary、候选版本和 `state_revision`，并检查城市、候选版本号、重复地点和活动状态。

### Provider 失败处理

路线 Provider 返回 `rate_limited`、`provider_unavailable` 或 `provider_timeout` 时，后端原有失败关闭逻辑继续生效，不能生成空路线候选，也不会修改活动行程。前端将这些错误显示为“路线服务配额暂时不可用，地点尚未加入候选行程”或“路线服务暂时不可用，地点尚未加入候选行程”。

API Client 仍区分 HTTP 业务错误、请求超时和网络连接错误。HTTP 4xx/5xx 的服务端错误码会保留，Provider 失败不会伪装成网络连接失败。加入按钮在请求期间保持禁用，失败时不会显示成功反馈。

已有待确认候选时，仍以服务端最新候选的 `daily_plan` 创建替代候选，不覆盖活动版本。候选只有在用户接受后才成为活动版本。

## 三、行程编辑退出

行程编辑器现在区分三种状态：本地尚未保存的 `editDays` 或 AI 文本，服务端已生成但未确认的候选，当前活动行程。

- “返回探索”会携带当前行程上下文，存在本地未保存修改时先确认。
- “放弃本次编辑”只恢复本地编辑基准，不删除活动行程，不接受或拒绝候选。
- 候选“拒绝”继续调用现有候选拒绝接口，与本地编辑放弃分开。
- 没有未保存修改时不会弹出确认框。

## 四、顶部入口

Layout 顶部已移除无实际功能的通知铃铛和人物头像，保留 CITY QUEST 标识以及探索、行程、Agent、收藏四个导航入口。没有新增登录、个人中心或通知功能。

## 五、修改文件

- `city_quest/db/models/place.py`
- `alembic/versions/20261219_0010_discovery_saved_state.py`
- `city_quest/domain/catalog.py`
- `city_quest/repositories/discovery.py`
- `city_quest/services/exploration_catalog.py`
- `city_quest/api/explorations.py`
- `frontend/src/api/types.ts`
- `frontend/src/api/client.ts`
- `frontend/src/App.tsx`
- `frontend/src/components/Layout.tsx`
- `frontend/src/pages/CollectionPage.tsx`
- `frontend/src/pages/ExplorePage.tsx`
- `frontend/src/pages/PlacePage.tsx`
- `frontend/src/pages/ItineraryPage.tsx`
- `tests/integration/test_migrations.py`
- 既有收藏、Place 搜索和 API 集成测试文件

没有修改 Agent、Loop、Critic、Provider Adapter、地图 Provider、GPS、Demo、Trail、ArrivalEvent 或 AI 景点解释入口。

## 六、自动化验证

- 定向测试 `uv run pytest tests/integration/test_discovery.py tests/integration/test_places.py tests/integration/test_frontend_api.py tests/integration/test_itineraries.py -q`：**28 passed**。
- Migration 测试：**2 passed**。
- 全量 `uv run pytest -q`：**180 passed**。
- `npm run check`：通过。
- `npm run build`：通过。
- `uv run python -m compileall -q city_quest`：通过。
- 临时 SQLite `alembic upgrade head` 与 `alembic check`：通过。

新增和回归覆盖收藏独立状态、收藏列表过滤、取消收藏保留发现状态、搜索规范城市、现有候选流程和 Migration schema。没有调用真实 Provider。

## 七、真实浏览器验收清单

当前环境没有浏览器自动化工具，以下清单需要人工执行：

1. 启动前先备份正式 SQLite，运行 `uv run alembic upgrade head`，再重启后端。
2. 打开探索页，点击附近地点的空心书签，确认变为实心。
3. 打开地点详情，点击收藏，确认同一地点在收藏页出现。
4. 在收藏页点击实心书签取消收藏，确认立即移除。
5. 从行程页进入探索，搜索同一目的地的真实地点并点击加入候选。
6. 观察成功时返回待确认候选，活动行程保持不变。
7. 模拟或观察路线 Provider 配额失败，确认提示明确说明路线服务不可用，且没有生成虚假候选。
8. 在行程编辑器修改地点时间或顺序，点击返回探索，确认有未保存修改时出现确认框。
9. 点击放弃本次编辑，确认只清除本地编辑，活动行程和服务端候选不被删除。
10. 在有候选时点击拒绝，确认使用现有拒绝接口。
11. 检查顶部只有 CITY QUEST、探索、行程、Agent、收藏，没有通知铃铛和人物头像。

## 八、尚未解决的问题

- 正式数据库尚未应用 `20261219_0010`，收藏闭环在正式运行环境完成验收前有迁移前置条件。
- 本地 8000 端口上的旧后端进程需要重启后才能加载当前代码。
- 真实浏览器交互未执行。
- 真实 Provider 配额和路线成功率未在本阶段测试。
- 项目仍没有已接入的 AI 景点解释 API 或服务，现有入口和不可用边界保持不变。

本阶段没有修改 Agent 架构、Provider 核心实现或正式数据库业务数据。
