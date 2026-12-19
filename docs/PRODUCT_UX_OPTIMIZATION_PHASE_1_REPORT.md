# CITY QUEST 产品体验优化第一阶段报告

完成日期：2026-12-19（Asia/Shanghai）

## 总结

已完成探索页、地点详情、路线、收藏和行程编辑页的有限范围调整。行程编辑入口可把行程 ID 和待处理候选版本号传入探索页。搜索结果只在该上下文有效且候选状态未变化时提供“加入候选”。该操作复用现有候选 API；已有候选时通过现有手动候选修订接口创建替代候选，加入后仍待用户确认。

本阶段没有修改 Agent、Provider、MCP、Skills、移动轨迹、到达检测或候选接受/拒绝规则。数据库结构和 Migration 未改变。由于当前环境没有浏览器自动化工具，没有进行真实浏览器点击验收。

## 修改前发现

- 探索页把会话状态、会话 ID、修订号和轨迹入口放在“当前探索”板块中，附近发现标题重复提示数量限制。
- 地点详情页有大面积装饰图片区、坐标和城市内部信息、未接入知识页签、冗余说明卡片。
- 路线页加载全城地点，并将它们全部传给地图；距离统计在分段部分缺失时没有说明汇总是否完整。
- 收藏页按当前探索会话展示已发现、已选择和已收藏三类状态。
- 行程页既展示候选日程，也重复展示完整活动日程，并有独立的加入地点面板和详细 Loop 事件日志。
- `ItinerarySnapshot` 的 stop 只暴露 `place_id`，前端没有可靠的标准地点名来源，部分显示路径直接回退为 UUID。
- 后端已有候选地点 proposal API，路径为 `/{itinerary_id}/places/{place_id}/proposal`。待确认候选的完整修订已有手动修订 API。收藏数据也已有按探索会话读取的服务层，可通过状态筛选扩展为服务端只读收藏数据。
- 当前地点详情中的 AI 景点解释按钮实际处于禁用状态。代码库没有对应的解释 API 或服务实现，因此本阶段保留该按钮和边界说明，没有声称该能力当前可用。

## 实施内容

### 探索页

移除了“当前探索”整块展示、会话标识和轨迹详情入口，简化附近发现标题，并保留附近发现实际列表、搜索状态和地图。附近展示仍由现有 `selectNearbyDiscoveries` 限制为最多 5 项，搜索仍只使用本次独立搜索结果。附近刷新按钮保留，地图无会话时也提供 Normal GPS 位置启动入口。地图点击传送及其 Demo 来源语义未改动。

搜索仍使用递增请求编号。每次搜索开始会清空旧结果，失败时不以附近结果替代。请求编号失效的旧响应不会提交搜索结果。

### 地点详情

移除了装饰性大图片区、城市 ID、坐标系、占位评分、无关数据边界卡片和重复探索状态卡片。详情页保留地点名称、分类、地址、资料来源、核验状态、地点知识资料区域，以及收藏和加入候选操作。AI 景点解释的既有禁用入口未删除，当前不可用状态与仓库实际实现一致。

### 路线页

路线地图现在只接收活动行程 stops 对应的 Places、活动行程路线段和路线几何，不再接收全城 Place 列表、附近发现、当前定位或轨迹。地图使用路线覆盖物自动调整视野。距离和耗时分别统计有 Provider 值的路线段，分段数据不完整时标明“部分数据”；没有实际数值时显示“尚未获取路线数据”。没有使用直线距离补值。

### 收藏页

收藏页只请求后端状态为 `saved` 的探索记录，并提供详情链接和取消收藏。后端列表接口新增 `status=saved` 筛选，筛选由 `DiscoveryRepository` 和 `ExplorationCatalogService` 执行。数据仍来自现有收藏状态记录，没有在前端将所有探索地点伪造成收藏列表。

### 搜索结果加入候选

行程页入口携带当前行程 ID 和候选版本号进入探索页。探索页只有在当前活动行程匹配该导航上下文，且该上下文中的候选版本仍然有效时才显示加入操作。提交前重新读取行程和版本历史，使用服务端最新 `state_revision`，并检查候选是否变更、地点是否重复。没有有效行程上下文的普通探索搜索不会显示操作。

没有待确认候选时复用现有 `proposePlace` 接口。有待确认候选时，按候选 `daily_plan` 生成现有手动修订接口所需的完整日期计划，避免依据旧活动版本覆盖待确认候选。提交成功后跳回行程页，显示候选且保留接受确认步骤。地点详情页的加入按钮也读取当前修订和候选版本，沿用同一组后端接口。

### 行程页

移除了详细 Loop 事件、Agent/tool 执行文本和独立“加入景点”面板。失败或澄清状态保留简洁状态、原因和 Agent 页面入口，Agent trace 与 API 未删除。

移除了手动编辑器中重复的直接加地点控件，并提供进入探索搜索的入口。手动调整顺序、日期、到达时间、停留时长、删除、AI 对话修改、候选查看、接受和拒绝仍然保留。活动行程只显示简要状态，不再重复渲染全部 stop 和每日计划。

候选和活动行程快照现在包含只读 `place_name`。后端通过 stop 的内部 `place_id` 批量读取 `Place` 规范名称。若关联数据确实缺失，响应明确返回“地点资料缺失（ID）”。数据库 ID 和外键关系没有变化。前端名称解析优先使用已有地点数据，再用快照 `place_name`，只有关联缺失时才显示异常占位。

## 修改文件

| 文件 | 内容 |
| --- | --- |
| `frontend/src/pages/ExplorePage.tsx` | 移除冗余探索信息板块，保留附近刷新和 GPS 入口，加入带上下文校验的搜索结果候选操作。 |
| `frontend/src/pages/PlacePage.tsx` | 简化地点详情布局，保留收藏与候选操作，并在最新活动版本或待确认候选上创建候选修改。 |
| `frontend/src/pages/RoutePage.tsx` | 仅绘制活动行程地点与路线，正确呈现缺失或部分真实路线统计。 |
| `frontend/src/pages/CollectionPage.tsx` | 页面只读取收藏数据并提供详情和取消收藏。 |
| `frontend/src/pages/ItineraryPage.tsx` | 移除内部日志、重复活动行程和独立加地点面板，提供带版本上下文的探索入口。 |
| `frontend/src/map/AmapView.tsx` | 支持调用地图视野适配以容纳路线地点和路线覆盖物。 |
| `frontend/src/api/client.ts` | 收藏列表支持 `saved` 状态筛选。 |
| `frontend/src/api/types.ts` | 增加 stop 名称和行程活动状态字段。 |
| `frontend/src/styles.css` | 为简化后的详情、搜索操作和状态反馈调整样式。 |
| `city_quest/api/explorations.py` | 收藏列表读取支持 `status=saved` 查询。 |
| `city_quest/services/exploration_catalog.py` | 按发现状态过滤服务端记录。 |
| `city_quest/repositories/discovery.py` | 查询层支持可选状态过滤。 |
| `city_quest/domain/itinerary.py` | 增加只读 `ItineraryStopSnapshot.place_name`。 |
| `city_quest/services/itineraries.py` | 快照通过规范 Place 关联提供 stop 名称。 |
| `tests/integration/test_itineraries.py` | 验证 itinerary stop 名称来自规范地点记录。 |
| `tests/integration/test_discovery.py` | 验证收藏状态筛选只返回 saved 记录。 |
| `docs/PRODUCT_UX_OPTIMIZATION_PHASE_1_REPORT.md` | 本报告。 |

## 业务能力和数据影响

- Super Agent、Agent Loop、Discovery、Route、Workflow Critic、Tool Registry、MCP、Skills 和 Agent trace 未修改或删除。
- AI 初始规划、Provider POI 搜索、真实步行路线、候选接受/拒绝和活动版本切换规则未修改。
- GPS、Demo 传送、轨迹、到达检测和收藏状态写入逻辑未修改。
- 地点收藏、地点详情和路线 Provider 数值仍来自原业务数据。
- 没有数据库 Schema 或 Migration 变化。`alembic check` 未发现新操作。
- 没有修改正式 `.env` 或正式数据库。

## 自动化验证

- 相关集成测试 `uv run pytest tests/integration/test_itineraries.py tests/integration/test_discovery.py tests/integration/test_explorations.py -q`：**23 passed**。
- 全量 `uv run pytest -q`：**178 passed**。
- 现有前端 Node workflow snapshot 测试：**2 passed**。
- `npm run check`：通过。
- `npm run build`：通过。
- `uv run python -m compileall -q city_quest`：通过。
- `uv run alembic check`：`No new upgrade operations detected.`

自动化验证证明 API schema、service 行为、行程名称映射、TypeScript 类型和前端打包通过。测试使用项目现有 Mock/测试数据库设施，不代表真实 Provider 验收。

## 真实页面和 Provider 验收

没有执行真实浏览器点击验收。当前执行环境没有可用浏览器工具，项目也没有安装 Playwright 或 Puppeteer。路线视野、跨页搜索后加入候选、候选存在时的手动替代版本、收藏取消等交互没有通过真实浏览器逐项检查，因此不能宣称完整产品体验已验收。

本阶段没有调用真实 LLM、POI 或路线 Provider，不能视为真实 Provider 验收。

## 未解决事项和风险

- 仓库当前没有可用的 AI 景点解释 API、服务或 Agent。现有按钮仍处于禁用状态，本阶段只保留该入口，没有实现或验证解释能力。需要产品后续单独定义服务来源和业务合同。
- 搜索结果加入已有多日候选时通过手动修订接口重新计算候选路线。新增地点暂排在首日末尾的合理建议时间，仍应在真实浏览器中检查不同日期和时段的体验。
- 如果用户从旧页面或书签直接打开探索页，缺少行程编辑导航状态时不会出现加入候选按钮。这是为避免普通探索误写行程而设的有效上下文规则。
- 当前仓库根目录没有 Git 元数据，因此无法用 `git status` 核对提交状态。

本阶段只完成页面与交互代码和自动化验证，未完成真实浏览器或真实 Provider 验收。完成后停止，不自动开始下一阶段。
