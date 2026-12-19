# Phase G 前端完整实现与联调报告

## 完成范围

已创建独立 React + TypeScript 前端，并通过共享导航实现九个可跳转页面。界面使用参考图中的浅色背景、白色卡片、蓝紫色强调、轻边框和统一留白。首页 Hero 使用本地 CSS 山脉与城市轮廓绘制，不把示意图当作实际地图或地点照片。源码已格式化，包含 17 个 TypeScript/CSS 文件，约 4,796 行、131 KB，其中包括统一设计系统样式。

| 页面 | 实际功能 |
| --- | --- |
| 首页 | 长沙入口、开始探索和三项核心能力入口 |
| 地图探索 | Provider 关键词搜索、地点详情跳转、创建 Normal/Demo 会话、发现状态和交互地图适配器 |
| Agent 协作 | 显示 E3 实际工作流响应、Route Agent、Critic、Tool 调用记录和候选状态 |
| 景点详情 | 查询后端 Place 资料、坐标和来源，明确显示缺少的知识/评分/游玩资料 |
| 行程规划 | 明确选择地点、创建初始行程、生成动态候选、接受/拒绝和查看版本历史 |
| 路线导航 | 显示活动版本路线距离、耗时、地点顺序，仅绘制 Provider 返回的有效路线几何 |
| 移动与到达 | 浏览器位置提交、Demo 方向键/暂停/继续/重置/传送/手动到达、轨迹回放和到达记录 |
| 城市问答 | 提供提问界面和服务不可用状态，不发送或生成假回答 |
| 探索成果 | 查询当前会话真实发现记录，查看地点并切换收藏状态 |

未提供数据的照片、天气、评分、票价、开放时间和文化介绍不会用演示内容补齐。景点到达不会自动打开详情，也不会调用 Guide。

## 技术结构

前端在 `frontend/` 中运行，不嵌入 FastAPI 进程。React Router 负责页面，统一 API Client 负责超时、错误解析和服务地址，`AmapView` 独立封装 AMap JavaScript SDK、POI 标记、路线、当前位置、轨迹断点与 Geofence。代码规模数字包含约 25 KB 的统一样式表，不代表应用业务逻辑体量。

后端新增一个坐标转换 API，并在地点搜索与初始行程提交处修复联调暴露的问题。Place Search Provider 坐标现在明确映射为领域 `GeoPoint`。初始行程持久化按 Trip、Itinerary、Version 的外键顺序逐层 flush，避免 SQLite 外键错误。没有新增数据库表或 Migration。

主要文件如下。

- 前端入口与导航位于 `frontend/src/App.tsx`、`frontend/src/main.tsx`、`frontend/src/components/Layout.tsx`。
- API 类型和统一请求位于 `frontend/src/api/types.ts`、`frontend/src/api/client.ts`。
- 地图 Adapter 位于 `frontend/src/map/AmapView.tsx`。
- 九个页面位于 `frontend/src/pages/`，统一样式位于 `frontend/src/styles.css`。
- 新 REST 适配器位于 `city_quest/api/coordinates.py`、`city_quest/services/exploration_catalog.py`，现有 Place、Exploration 和 Itinerary 路由经过小范围扩展。
- 新增端到端 HTTP 验收位于 `tests/integration/test_frontend_api.py`。

## 实际 API 对接

前端调用：

- `GET /health/ready`
- `GET /api/v1/places?city_id=...`、`POST /api/v1/places/search`、`GET /api/v1/places/{place_id}`
- `POST /api/v1/coordinates/convert`
- `POST /api/v1/explorations`、`GET /api/v1/explorations/{id}`、`POST /api/v1/explorations/{id}/position`
- Demo 的 `move`、`pause`、`resume`、`reset`、`teleport`、`arrival-trigger` 接口
- `GET /api/v1/explorations/{id}/trail`、`/arrivals`、`/discoveries` 和 `PATCH /discoveries/{place_id}/saved`
- `POST /api/v1/itineraries`、`GET /api/v1/itineraries/{id}`、`/history`
- `POST /api/v1/itineraries/{id}/places/{place_id}/proposal`、`/accept`、`/reject`

本阶段新增的 `POST /api/v1/coordinates/convert` 复用 Phase D `CoordinateTransformer`，地图显示将 WGS84 或 BD-09 转为 AMap 使用的 GCJ-02，不在浏览器重复实现转换。收藏只更新已发现地点的状态，不会直接创建行程。

前端开发来源 `http://localhost:5173` 和 `http://127.0.0.1:5173` 已加入 FastAPI CORS。没有加入认证系统或新的后端业务架构。

## Agent 工作流

新增景点操作调用现有 `ItinerarySuperAgent.propose_addition`。工作流经 Route Agent、已注册的步行路线 Tool 和确定性 Route Critic 检查，并返回候选版本、差异摘要和 Tool 执行记录。活动版本直到用户接受候选才会切换。

Agent 页只展示该 API 响应中的工作流名称、状态、任务 ID、候选、Mock 标记和 Tool 记录。后端没有跨请求的 Workflow 历史查询 API，因此页面不伪造 Discovery、MCP 或历史任务执行记录。当前 E3 路线更新使用确定性 Route Critic，没有声称调用 LLM Critic。

## 地图、坐标和配置

浏览器地图使用独立 AMap JavaScript Adapter。配置 `frontend/.env` 中的 `VITE_AMAP_JS_KEY` 后才会加载交互地图。`VITE_AMAP_SECURITY_CODE` 可按 AMap JavaScript SDK 要求配置。两者都不是服务端 Web Service 密钥。高德服务端 POI/路线仍使用 `CITYQUEST_AMAP_WEB_SERVICE_KEY`，不得复制到浏览器。

当前环境没有浏览器地图 Key，所以本次截图和运行验证显示“地图尚未配置”。没有执行真实高德地图、POI 或路线线上调用。默认后端也未配置 Places/Routing Key。关键词搜索会返回明确的 `provider_not_configured`。主流程端到端测试使用显式 `is_mock=true` 的测试 Provider，测试数据不会写成真实服务结果。

路线只有在后端提供至少两个有效 Provider 几何坐标时才绘制。缺少几何时显示不可用。轨迹读取后遵循 F2 discontinuity 标记拆段。Geofence 只会在当前行程目标 Place 具有真实领域坐标时显示其后端配置半径，不使用 Discovery 150 米移动阈值替代。

## 定位和演示交互

Normal 模式通过浏览器 Geolocation API 获取单次定位样本，页面显示权限失败、超时等反馈，再向 F1/F2/F3 提交位置。服务端记录仍只是客户端报告的位置，不代表硬件来源已经认证。真实设备端到端定位没有验证。

Teacher Demo 方向键和屏幕按钮调用 F1 确定性移动接口。暂停、继续、重置、传送和手动到达复用已有 API。来源和 Mock 标记保留在状态及轨迹中。传送和重置按服务端 discontinuity 展示。轨迹回放只播放已查询到的后端轨迹。现有后端没有删除轨迹 API，因此“清空显示”只清除当前页面展示，不会删除服务端数据。

成功到达后只更新进度并展示到达事件和路线候选状态，不自动显示景点介绍或触发知识讲解。

## 测试和运行验证

- `uv run pytest tests/integration/test_frontend_api.py -q`：4 passed。包含坐标转换、未配置 Provider 错误、发现列表和收藏边界、CORS，以及使用明确 Mock Provider 的搜索→初始行程→动态候选→查询→接受完整 HTTP 流程。
- `uv run pytest tests -q`：133 passed，0 failed。
- `npm run check`：TypeScript 检查通过。
- `npm run build`：Vite 生产构建通过，生成约 320 KB JavaScript 和 25 KB CSS，gzip 后约 100 KB 与 6.2 KB。
- `uv run alembic check`：No new upgrade operations detected。
- `uv run python -m compileall -q city_quest`：通过。
- FastAPI 实际启动后 `GET /health/ready` 返回 HTTP 200，状态为 `ready`、数据库为 `ready`。
- Vite 实际启动于 `http://127.0.0.1:5173/`，并用 Edge 无头浏览器检查首页和探索页布局。地图未配置提示与当前配置一致。
- 真实地图、真实 POI、真实路线、真实设备 GPS 均没有在线/设备验证。

## 尚未接入的后端能力

- Guide Agent / 城市知识检索 API 不存在。知识页不提交消息，景点 AI 讲解入口明确禁用。
- Agent Workflow 没有持久任务查询 API。Agent 页显示本浏览器中最近一次真实 E3 工作流响应，刷新后不会恢复工作流明细。
- 没有服务端清空轨迹 API。页面只支持清空当前显示与本地回放。
- 当前没有身份认证，前端使用现有示例型本地 actor ID `local-explorer`。其行为沿用现有后端接口边界。
- 未提供地点图片、天气、评分和知识来源时，页面明确留空。

## 启动方式

在 CITY QUEST 项目根目录分别启动后端和前端。

```powershell
uv run uvicorn city_quest.main:app --host 127.0.0.1 --port 8000
```

```powershell
cd frontend
npm ci
npm run dev
```

后端地址为 `http://127.0.0.1:8000`，前端地址为 `http://127.0.0.1:5173/`。复制 `frontend/.env.example` 为 `frontend/.env`，设置 `VITE_API_BASE_URL`。启用浏览器地图时，额外设置受域名白名单限制的 `VITE_AMAP_JS_KEY`。启用服务端 POI/路线时，按 `docs/PROVIDER_CONFIGURATION.md` 配置对应 CITYQUEST Provider 和 Web Service Key。

旧 Decision Time Machine 仓库和归档数据库没有被本阶段写入或修改。
