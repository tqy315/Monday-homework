# Phase 10：点击地图传送与 Demo 交互整合报告

完成日期：2026-12-18（Asia/Shanghai）

## 1. 完成结论

Phase 10 的地图点击传送整合已完成。

- Explore 主地图支持点击空白区域进行 Demo 传送。
- 没有探索会话时，第一次点击会创建关联当前行程的 Teacher Demo 会话并以点击点作为演示起点。
- 已有 Teacher Demo 会话复用原有 `POST /api/v1/explorations/{id}/demo/teleport`。
- Normal 会话点击地图不会改写设备 GPS，并显示明确提示。
- Marker 点击只打开地点选择详情，不触发传送。
- 搜索状态继续只显示搜索结果，传送后的附近刷新不会覆盖搜索 Marker。
- 顶部独立“移动与到达”入口已隐藏，轨迹和到达详情仍可从 Explore 会话区进入。
- 行程候选卡增加“进入地图探索”入口。

## 2. 修改前页面和移动数据流

修改前的数据流如下：

```text
Itinerary candidate
  → 用户手动接受候选
  → Explore 页面
  → 用户创建 Normal 或 Teacher Demo 会话
  → Movement 页面提供键盘、暂停、继续、重置和地点传送
  → Demo teleport API
  → ExplorationService.teleport_demo()
  → TrailPoint / discontinuity / Discovery Tracking
```

`ExplorePage` 原本只负责 Normal GPS 起点和 Teacher Demo 起点按钮。`AmapView` 只有地点 Marker 选择回调，没有空白地图点击回调。`MovementPage` 中已有 `api.demoTeleport()` 调用，但用户必须进入该独立页面才能使用传送。

后端已经具备完整的 Demo 传送服务。`ExplorationService.teleport_demo()` 检查 Teacher Demo 会话、revision 和坐标系，通过统一 `_save()` 事务写入位置、TrailPoint 和 `is_discontinuity=true`，之后由 `ExplorationTrackingService` 触发已有 Discovery 流程。

## 3. 点击地图传送实现

### 地图组件

`AmapView` 增加 `onMapClick` 回调。高德地图实例监听空白区域 `click`，将经纬度作为 GCJ-02 坐标回传给 Explore 页面。

地点 Marker 点击会停止事件传播并调用 `onSelectPlace`。路线 Polyline、轨迹 Polyline 和 Geofence Circle 设置 `bubble: false`，避免地图交互元素冒泡成传送请求。当前人物 Marker 没有传送回调。

### Explore 页面

`ExplorePage.teleportFromMap()` 只复用现有 API：

- 无会话：`api.createExploration("teacher_demo", itinerary_id, point)`。
- Teacher Demo 会话：`api.demoTeleport(session_id, point, state_revision)`。
- Normal 会话：拒绝地图传送，保留设备 GPS 事实边界。

成功后调用现有 `state.refresh()`，同步探索位置、TrailPoint、附近发现、到达摘要和行程状态。页面显示“演示位置已更新，附近发现正在刷新”，并明确保留 Demo 来源。失败时显示“当前位置未改变”。

传送使用 `teleportRequest` 请求序号和 `busy` 状态。传送期间不接受重复点击，旧请求返回后不能覆盖新请求状态。

## 4. Demo 与统一用户体验

用户界面不再在 Explore 页顶部显示“Normal 模式”或“Teacher Demo”产品状态，改为统一的“地图探索”状态。未开始探索时保留“Normal · 真实设备位置”入口，用户也可以直接点击地图创建 Demo 会话。两种底层来源仍然分开：

- Normal 仍使用浏览器 Geolocation 和 `updatePosition`，服务端记录设备 GPS、`is_mock=false`。
- 地图点击仍使用 Teacher Demo API，服务端记录 `DEMO_START` 或 `DEMO_TELEPORT`、`is_mock=true` 和 discontinuity。

这统一了地图操作入口，没有把 Demo 坐标伪装成真实 GPS。

## 5. 独立移动轨迹页面处理

顶部导航中隐藏了独立“移动与到达”图标入口。Movement 页面本身没有删除，仍可通过 Explore 会话区的“轨迹与到达详情”进入，保留：

- 轨迹列表和回放。
- 服务端 Trail 清空。
- Pause、Resume、Reset。
- Teacher Demo 地点传送备用入口。
- Demo 手动到达。
- Geofence 和 ArrivalEvent 展示。

TrailPoint、Trail Service、ArrivalEvent、discontinuity、坐标系和来源字段均未修改。

## 6. Phase 9 状态隔离保持情况

Explore 页面继续使用 Phase 9 的 `searchMode`、`searchRequest` 和 `activePlaces` 规则：

- 正常浏览使用最多 5 个附近发现地点。
- 搜索状态使用独立搜索结果。
- 地图点击传送不会清除 `results` 或退出 `searchMode`。
- 传送后 `state.refresh()` 更新附近发现，但搜索状态下 Marker 仍来自搜索结果。
- 搜索请求序号保护不变。
- Marker 和列表仍共享同一展示集合。

浏览器实测搜索后点击搜索 Marker，未产生探索 POST 请求，且打开了地点选择详情，证明 Marker 不会误触发传送。

## 7. 修改文件

| 文件 | 修改内容 |
| --- | --- |
| `frontend/src/map/AmapView.tsx` | 增加地图空白点击回调、Marker 事件阻断、路线和 Geofence 冒泡隔离 |
| `frontend/src/pages/ExplorePage.tsx` | 增加地图点击 Demo 起点/传送、请求反馈、请求序号和统一地图提示 |
| `frontend/src/pages/ItineraryPage.tsx` | 候选行程增加进入地图探索入口 |
| `frontend/src/components/Layout.tsx` | 隐藏顶部独立移动与到达入口，保留页面路由和功能 |
| `docs/PHASE_10_REPORT.md` | 本报告 |

没有修改后端 Python、数据库模型、Alembic Migration、Agent、Provider、AI 旅行规划核心流程或旧项目。

## 8. 自动化验证

- TypeScript：`npm run check` 通过。
- 前端生产构建：`npm run build` 通过。
- Python compileall：通过。
- Alembic：`No new upgrade operations detected.`
- Phase 9 之前全量 pytest：167 passed。

本阶段没有后端代码改动。已执行前端构建和后端编译/Migration 检查，既有全量 pytest 基线为 167 passed。

## 9. 实际浏览器验证

使用现有 `start-city-quest.ps1 -SkipBrowser` 启动真实后端和前端，并使用 Edge headless 浏览器：

### 空白地图点击

- Explore 页面 HTTP 200。
- AMap JS SDK 已加载，`window.AMap=true`。
- `.map-canvas` 存在。
- 点击空白地图后实际发出 `POST /api/v1/explorations`。
- 页面显示演示位置已更新反馈。
- 页面显示位置来源相关提示。

### 搜索状态和 Marker

- 搜索“岳麓山”后地图显示搜索结果 Marker 和结果列表。
- 搜索状态下点击 Marker 没有发出探索 POST 请求。
- 地点选择详情浮层打开，说明 Marker 点击与传送事件已隔离。

浏览器控制台仍出现一个不影响地图初始化的 HTTP 404 资源请求，该问题在 Phase 9 已记录，本阶段没有扩大范围修复。真实浏览器没有执行需要用户确认的 candidate 接受操作，也没有伪造 GPS。

## 10. 回归范围

- Agent、AI 旅行规划和 DeepSeek Provider：未修改。
- AI 景点解释入口：未修改。
- AMap POI 和 Walking Route Provider：未修改。
- Normal GPS：仍保留，地图点击不会改写 Normal 会话。
- Demo 位置：仍通过原有后端 teleport API。
- TrailPoint 和 discontinuity：后端逻辑未改动。
- ArrivalEvent、Demo 手动到达和 GPS 到达：后端逻辑未改动。
- Phase 9 搜索隔离和附近最多 5 个：前端展示规则保留。

## 11. 未解决问题

- 本次浏览器验证通过了 Demo 会话创建和搜索 Marker 隔离，但没有在已有 Teacher Demo 会话上重复点击多次并人工检查每个附近 Discovery 结果。
- 控制台 HTTP 404 资源请求仍存在，不影响本阶段地图初始化和点击传送。
- 顶部导航隐藏了 Movement 图标，但页面路由和 Explore 入口仍保留。后续若产品决定完全移除页面，需要单独评估轨迹回放和到达管理的替代入口。

Phase 10 完成后停止，未开始 Phase 11。
