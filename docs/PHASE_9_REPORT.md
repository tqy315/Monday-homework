# Phase 9：地图附近发现与搜索结果展示优化报告

完成日期：2026-12-18（Asia/Shanghai）

## 1. 完成结论

Phase 9 的前端展示优化已完成。

- 正常浏览时，附近发现通过统一展示集合去重、排序并最多显示 5 个地点。
- 主动搜索后，地图 Marker 和搜索结果列表只使用本次搜索结果。
- 搜索期间的附近发现后台刷新不会覆盖搜索结果。
- 清空搜索或将输入清空后恢复附近发现展示。
- 搜索请求使用递增请求号，旧响应不会覆盖新搜索。
- 地图 Marker 和附近地点列表使用同一展示集合。

本阶段没有修改后端、数据库、Provider、Agent、移动 Demo、轨迹或到达逻辑。

## 2. 修改前数据流

原来的 `ExplorePage` 同时维护主动搜索 `results` 和全局 `state.discoveries`，但地图通过以下合并集合渲染：

```text
搜索结果 + 附近发现 → 按 Place ID 去重 → AmapView places
```

因此主动搜索成功后，附近发现仍会进入地图 Marker。侧边附近列表也始终展示全部 `state.discoveries`。搜索请求没有请求序号，旧搜索响应存在覆盖较新状态的可能。

附近发现数据来自探索会话的 `GET /api/v1/explorations/{session_id}/discoveries`。主动搜索数据来自 `POST /api/v1/places/search`。后端原始结果和数据库记录没有被修改。

## 3. 附近地点最多 5 个

新增 [explorePresentation.ts](/D:/vscode/project/agent-Monday/city-quest/frontend/src/pages/explorePresentation.ts)，其中 `selectNearbyDiscoveries()` 负责最终展示集合：

1. 以内部 Place ID 去重。
2. 优先使用地点坐标和当前位置计算地理距离。
3. 距离相同时优先 `verified`，再优先 `partially_verified`，最后是其他质量状态。
4. 最后按地点名称稳定排序。
5. 使用 `slice(0, 5)` 限制最终展示数量。

地图的 `places` 和附近列表都使用 `nearbyDiscoveries`。后端返回的完整 `state.discoveries` 仍然保留，因此 Collection 页面和详情功能不会丢失原始发现数据。地点不足 5 个时只显示实际地点。

## 4. 搜索与附近发现状态隔离

`ExplorePage` 增加了独立的 `searchMode` 状态：

| 状态 | 地图 Marker 来源 | 附近列表 | 搜索结果列表 |
| --- | --- | --- | --- |
| 正常浏览 | 最多 5 个 nearbyDiscoveries | 最多 5 个 | 隐藏 |
| 搜索中 | 空集合或当前搜索结果 | 隐藏附近地点 | 显示加载/结果状态 |
| 搜索成功 | 当前搜索结果 | 显示“搜索中隐藏”提示 | 只显示本次结果 |
| 搜索失败 | 空集合 | 不回退显示附近地点 | 显示失败状态 |
| 清空搜索 | 最多 5 个 nearbyDiscoveries | 恢复 | 隐藏 |

搜索结果通过 `uniquePlaces()` 独立去重。搜索成功不会写入 `state.discoveries`，附近发现刷新也不会修改 `results`。搜索失败时清空当前结果，避免旧搜索或附近地点被伪装成新搜索结果。

搜索输入旁新增“清空”按钮。用户将输入清空时也会退出搜索状态、清除当前结果并恢复附近展示。

## 5. 异步请求竞态处理

每次搜索递增 `searchRequest.current`。响应回调只有在请求编号仍为当前编号时才允许更新结果、状态和选择地点。旧请求返回后不会覆盖新请求。

探索会话切换时，附近发现加载 effect 使用 active 标记。旧会话的异步响应不会写入当前附近发现状态。

搜索期间人物移动、附近发现刷新或探索会话刷新仍可更新全局附近数据，但地图展示由 `searchMode` 决定，因此不会覆盖当前搜索结果。

## 6. 修改文件

| 文件 | 修改内容 |
| --- | --- |
| `frontend/src/pages/explorePresentation.ts` | 新增附近地点去重、距离排序、数据质量排序和 5 条展示限制 |
| `frontend/src/pages/ExplorePage.tsx` | 增加搜索状态隔离、请求竞态控制、清空搜索、附近展示集合和共享 Marker/列表数据 |
| `docs/PHASE_9_REPORT.md` | 本报告 |

没有修改后端 Python、数据库模型、Alembic Migration、Provider、Agent、AI 行程规划、Demo 移动或轨迹系统。

## 7. 自动化验证

- 全量 pytest：167 passed，200.73 秒。
- TypeScript：`npm run check` 通过。
- 前端生产构建：`npm run build` 通过，Vite 构建完成。
- Python compileall：通过。
- Alembic：`No new upgrade operations detected.`

前端项目没有配置独立 Vitest/Jest 测试入口，因此展示集合逻辑通过 TypeScript 编译、生产构建和代码路径检查验证。后端全量回归确认核心 API、Agent、行程、移动、轨迹和到达功能未被破坏。

## 8. 实际页面验证

使用项目现有 `start-city-quest.ps1 -SkipBrowser` 启动入口后：

- 后端 `/health/ready` 启动检查通过。
- 前端 `http://127.0.0.1:5173/explore` 返回 HTTP 200。
- 浏览器实际加载了 `.map-canvas`。
- `window.AMap` 实际存在，AMap JS SDK 初始化成功。
- 页面没有 `.map-empty` 错误状态。
- 页面运行期间记录到一个 HTTP 404 资源请求，未阻止 Explore 页面和地图初始化。该请求未影响本阶段展示逻辑。

本次浏览器检查确认地图页面实际加载。没有在真实浏览器中创建新搜索和多次移动数据来消耗真实 Provider 额度，因此搜索竞态和附近刷新隔离以代码路径、构建和自动化回归为依据。

## 9. 核心功能影响范围

- Super Agent、Discovery Agent、Route Agent、WorkflowCriticAgent：未修改。
- Agent Loop、90 秒 deadline 和最大迭代次数：未修改。
- AI 旅行规划和候选确认：未修改。
- AMap POI、步行路线 Provider：未修改。
- 地点详情和 AI 景点解释入口：未修改。
- Teacher Demo、Normal 定位、传送、轨迹和到达：未修改。
- 数据库和 Migration：未修改。

## 10. 未解决问题

- 附近地点的距离排序使用前端现有坐标数值计算，未额外调用坐标转换 API。排序只用于展示优先级，不改变后端地点事实。
- 页面实际验证发现一个不影响地图初始化的 404 资源请求，本阶段没有扩大范围处理。
- 本阶段没有新增浏览器端自动化测试框架。后续若需要持续验证搜索竞态，可在独立前端测试基础设施中补充组件测试。

Phase 9 完成后停止，未开始 Phase 10。
