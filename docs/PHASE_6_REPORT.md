# CITY QUEST Phase 6 报告

日期：2026-12-17

## 完成范围

Phase 6 检查了已有 TrailPoint、浏览器工作流状态和 AMap POI 图片字段，只补齐当前确实缺少的行为。

## A. 轨迹清空与数据库同步

新增 `DELETE /api/v1/explorations/{session_id}/trail`。后端先检查指定 ExplorationSession 是否存在，再执行带 `exploration_session_id = session_id` 条件的 TrailPoint 删除，并在一个数据库事务中提交。数据库异常会 rollback，返回统一 `service_unavailable` 错误，不报告成功。响应包含 `session_id` 和实际 `deleted_count`。没有调用 Location/Exploration 删除、Discovery、Arrival 或 Itinerary 删除逻辑。

Movement 页面点击“清空轨迹”后先等待 DELETE 响应。只有服务端确认成功，页面才清空 App 内 TrailPoint、地图轨迹、轨迹表和回放位置并显示删除数量。请求失败会保留原轨迹并显示失败状态。接口响应不是成功时，前端不会提前清空。

测试使用两个独立探索会话，确认目标会话 TrailPoint 变为 0、另一会话轨迹保留、探索会话与当前位置保留。还在清空相关性测试中保留 Discovery、ArrivalEvent、Itinerary 和 ItineraryVersion，并模拟删除后抛错，确认事务 rollback 后 TrailPoint 仍存在。

## B. 最近工作流展示快照

新增 `frontend/src/state/workflowSnapshot.ts`，只保存浏览器中最近一次工作流的版本化、脱敏展示快照。内容包括工作流类型、简短请求描述、Loop ID/状态/迭代数、限量 Trace 事件和执行摘要、Agent invocation 摘要、Tool 名称/状态/Mock 来源、Critic findings、最终结果摘要、候选版本引用和保存时间。快照不保留 Tool 参数、原始 Provider 响应、完整预算/地点响应或密钥字段。

新工作流覆盖旧快照。浏览器刷新后快照以 `restored` 来源恢复，在 Agent 页明确显示“上一次工作流结果”和保存时间语义。恢复只重建展示状态，不调用 LLM、Tool 或写数据库。若快照关联行程，客户端从服务端读取当前版本和版本历史，并按真实版本状态更新候选状态。快照本身不会设置 App 的候选行程对象，也不会覆盖服务端行程。

Agent 页面可以清除本地工作流展示。此操作只清除 localStorage。错误 JSON 或不兼容快照版本会被安全移除并显示提示，不会阻止应用渲染。

Node 内置测试使用模拟 localStorage 验证保存/恢复、敏感 Tool 参数不被持久化、刷新后候选状态以服务端历史为准、清除和损坏快照处理。命令是 `node --experimental-strip-types --test tests/frontend/workflowSnapshot.test.mjs`。

## C. 景点照片来源调查

检查了当前 `PlaceResult`、AMap 搜索和详情解析、Place 数据模型和前端地点/行程卡片。项目的 AMap Adapter 只解析地点名称、类别、地址、坐标、Provider ID 和来源信息，未解析或保存照片。项目没有配置其他图片 Provider。

于 2026-12-17 查阅了高德官方《搜索 POI（关键字搜索）》文档：

- 标题：《搜索 POI-高级 API 文档-开发指南-Web 服务 API》
- URL：<https://lbs.amap.com/api/webservice/guide/api/search>
- Adapter 请求使用 `extensions=all`，官方响应结构列有 `photos`，并说明该字段只存在于酒店相关 POI，且逐渐废弃。
- 该照片结构提供图片标题和链接，没有作者、版权或授权信息。对 CITY QUEST 景点照片而言，它无法证明景点图片匹配和展示许可。

因此本阶段没有将该字段包装成真实景点照片能力，也没有增加来源不明的图片 API、抓取网络图片、存储短期签名 URL或生成照片。现有地点详情与行程地点卡片继续显示明确占位文案。没有加入无效图片 URL，所以也没有图片加载失败路径需要处理。真实景点图片功能当前未实现，等待有可靠地点 ID 映射和展示许可的照片 Provider。

## 文件清单

### 新增

- `frontend/src/state/workflowSnapshot.ts`：保存、恢复、清除最新工作流展示快照并同步服务端候选状态。
- `tests/frontend/workflowSnapshot.test.mjs`：本地快照测试，不需新增 npm 依赖。
- `docs/PHASE_6_REPORT.md`：本报告。

### 修改

- `city_quest/repositories/trails.py`、`city_quest/services/trails.py` 和 `city_quest/services/exploration_tracking.py`：按 session 删除 TrailPoint 并在事务中提交。
- `city_quest/api/explorations.py`：新增 DELETE trail endpoint。
- `frontend/src/api/client.ts`、`frontend/src/pages/MovementPage.tsx`：调用服务器清空接口并在成功后同步页面状态。
- `frontend/src/App.tsx`、`frontend/src/pages/AgentsPage.tsx`：恢复最近快照、显示历史恢复标记、读取服务端当前候选状态、清除本地快照。
- `README.md`、`docs/ARCHITECTURE.md`、`docs/PROVIDER_CONFIGURATION.md`：更新轨迹删除、快照和照片来源边界。
- `tests/integration/test_exploration_tracking.py`、`tests/integration/test_frontend_api.py`：验证隔离删除、关联数据保留和事务回滚。

## 数据库 Migration

没有新增或修改 Migration。TrailPoint 已有探索会话外键和索引条件，现有模型足以按会话删除。Workflow 快照只存浏览器 localStorage，没有增加服务端历史表。

## 验证结果

| 检查 | 实际结果 |
| --- | --- |
| 清空轨迹、事务回滚和 REST 集成测试 | 3 passed |
| 工作流本地快照测试 | 2 passed |
| 全量 pytest | 162 passed，0 failed，用时 140.31 秒 |
| TypeScript | `npm run check` 通过 |
| 前端生产构建 | `npm run build` 通过 |
| Python 编译 | `python -m compileall -q city_quest alembic tests` 通过 |
| Alembic | `No new upgrade operations detected.` |
| HTTP readiness | 后端真实启动，`/health/ready` 返回 `status=ready`、`database=ready` |
| Revision API | OpenAPI 包含两个 Phase 5 revisions 路由，回归检查未发现路由故障 |

照片来源部分只验证官方文档和代码响应映射，没有执行图片 Provider 请求，因为没有合适的照片 Provider。Mock localStorage 测试不代表真实景点照片验证。

## 未完成事项和限制

- CITY QUEST 当前没有可信的景点照片 Provider，因此真实景点图片尚未接入，页面保留占位显示。
- 高德文档中酒店 `photos` 字段逐渐废弃，且缺少版权/署名信息，不应用于当前景点照片展示。
- 工作流快照受当前浏览器 localStorage 生命周期和容量限制，只保留最近一次展示结果，不保存服务端历史。
- 未实现实时工作流推送或任务恢复执行；快照只是静态历史展示。

## 阶段边界

本阶段没有新增认证、Agent、聊天历史数据库、Guide、预算 Agent 或后台任务系统，没有修改旧 Decision Time Machine 项目，也没有开始 Phase 7。
