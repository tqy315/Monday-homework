# CITY QUEST Phase 8 最终验收报告

验收日期：2026-12-17（Asia/Shanghai）  
项目：`D:\vscode\project\agent-Monday\city-quest`

## 1. 验收结论

Phase 8 完成了自动化回归、数据库备份和 Migration、真实 AMap/LLM 调用、Edge/Chrome 浏览器验收、最终代码阅读与答辩材料。真实 POI 搜索、步行路线、最小结构化模型请求、地图渲染、手动行程候选、接受/拒绝、Demo 到达、轨迹清空和 Workflow Snapshot 展示恢复均有实际运行记录。

**完整真实 AI 多日规划未通过。** 两次浏览器提交中，一次先被原有 20 秒前端等待时限中断，一次在 Super Agent 第 1 轮决策中以 `provider_timeout` 结束；没有通过 Mock 冒充成功。最小独立结构化模型请求真实通过。Normal GPS 没有在实体设备上验证。

## 2. Phase 8 修复

| 文件 | 修改 | 原因及验证 |
| --- | --- | --- |
| `frontend/src/api/client.ts` | HTTP 请求 timeout 可按调用指定；AI 初始规划与 AI 修订采用 200 秒上限，普通请求保持 20 秒。手动修改请求类型排除 `schedule_is_suggestion`。 | 浏览器真实规划耗时超过旧 20 秒等待，后端 Loop 的设置上限为 90 秒。手动 revision 原先将 UI 日程注释发送到 `extra=forbid` 的后端请求 Schema 并返回 422。修改后 TypeScript 检查、生产构建、浏览器手动候选及全量测试通过。 |
| `frontend/src/pages/ItineraryPage.tsx` | 不再把 `schedule_is_suggestion` 写入手动修改请求。 | 与后端 `ManualItineraryRevisionRequest` 保持一致。浏览器提交由 422 修复为成功创建候选。 |
| `city_quest/main.py` | CORS `allow_methods` 加入 `DELETE`。 | 浏览器轨迹清空请求的预检被 CORS 以 400 拦下。修改后预检 HTTP 200，页面清空 1 个服务端轨迹点并确认数据库剩余 0。 |
| `tests/integration/test_frontend_api.py` | 现有 CORS 测试同时检查 POST 和 DELETE 预检。 | 专项测试 1 passed。 |
| `README.md` | 增加最终验收、代码讲解、答辩及代码规模文档入口，并说明 AI 请求等待时间。 | 文档与现有入口和 Phase 8 修改一致。 |
| `docs/ARCHITECTURE.md` | 增加当前请求 timeout、手动 revision DTO 与 Phase 8 验收边界说明。 | 与实际设置、schema 和测试结果一致。 |
| `docs/PROVIDER_CONFIGURATION.md` | 修正地图验收描述，补充真实 Provider 最新结果和完整规划失败事实。 | 区分 SDK/地图渲染、最小 LLM 调用与完整规划状态。 |
| `docs/CODE_WALKTHROUGH.md` | 新增源码导览、调用关系、核心类、流程图和 ORM ER 图。 | 名称和关系以当前源码与 Migration 核对。 |
| `docs/DEFENSE_GUIDE.md` | 新增答辩图、技术问题、25 个追问回答及 8–12 分钟演示脚本。 | 未实现功能和真实 Provider 失败均如实标出。 |
| `docs/FINAL_ACCEPTANCE_REPORT.md` | 新增本报告。 | 汇总分类验收结果与环境状态。 |

没有增加 Agent、业务能力、数据库 Migration 或依赖。没有修改旧项目。Phase 8 只修复真实验收发现的前端等待、请求 DTO 和 CORS 问题。

## 3. Provider 与 Mock 验收结果

状态严格按实际调用区分。

| 状态 | 能力 | 实际结果 |
| --- | --- | --- |
| `REAL_PASS` | AMap 真实 POI 关键词搜索 | 经 AMap Web Service Adapter 对“岳麓山”和“橘子洲”各查询一次。每次 HTTP 200、每次返回 5 条，provider 为 `amap_web_service`，`is_mock=false`。返回 `provider_place_id`、地址/类别和明确 GCJ-02 坐标。 |
| `REAL_PASS` | AMap 真实步行路线 | 从两条真实搜索结果间调用一次，返回 HTTP 200、4,470 m、3,576 秒、19 steps、173 个路线几何点，几何坐标系 GCJ-02，`is_mock=false`。另在浏览器手动行程创建与修改过程中，Adapter 实际规划了 4,106 m、3,285 秒、164 个路线坐标的路线。没有以直线距离补造路线。 |
| `REAL_PASS` | OpenAI-compatible 最小结构化请求 | 使用 `OpenAIProvider.generate_structured()` 调用已配置模型，1 次 Adapter attempt，约 4,190 ms，输入 3,533 tokens、输出 16 tokens。Pydantic schema 检查通过，`is_mock=false`。 |
| `REAL_FAIL` | 完整 AI 多日旅行规划 | 浏览器对 AI 规划提交两次。第一次被原 20 秒前端 timeout 停止等待，后端请求后来在约 60.3 秒结束。第二次前端 timeout 已调至 200 秒，后端 Loop 在第 1 轮 Super Agent decision 返回 `planning_failed`、terminal reason `timeout`、错误 `provider_timeout`，未生成候选。Provider Settings 为 30 秒请求 timeout、最多 1 次有界重试。没有再次请求以消耗额度。 |
| `REAL_PASS` | Teacher Demo 位置与真实 Discovery Provider | 后端 Demo 移动运行后，Discovery Service 请求 AMap 周边搜索，HTTP 200，Provider `amap_web_service`、`is_mock=false`。产生一个 discovery batch 和 20 条 `discovered` 记录。它们没有自动变成 itinerary stop。 |
| `REAL_PASS` | AMap JavaScript Map | Headless Chromium 实际页面加载 `window.AMap` 和 Map instance；`/route` 页面 map canvas 为 713×431，有 3 个 marker 和 1 个路线图层。观察到 12 个 AMap/Autonavi 资源响应 HTTP 200。Edge 首轮 `/explore` 地图也初始化成功。 |
| `MOCK_PASS` | 自动化 Provider/Workflow 回归 | pytest 使用显式 Mock Provider、Mock LLM、HTTPX MockTransport 和临时数据库。Mock 结果仅作为执行机制验证，不计为真实线上调用。全量结果见第 8 节。 |
| `NOT_TESTED` | Normal 模式实体设备 GPS | 本次没有真实手机/电脑硬件位置权限场景。后端只收到客户端报告的位置，不能证明硬件来源。自动化位置测试不能代替设备验收。 |
| `UNSUPPORTED` | 真实景点照片、Guide/知识检索 | 当前没有可靠、带展示许可的景点照片 Provider，也没有知识检索 API/Guide 产品流程。页面保留占位。 |
| `UNSUPPORTED` | 公交、驾车、多模式真实路线 | 初始多日规划目前只有 walking Provider route。其他模式显式标 unavailable/unsupported，不产生模拟路线。 |

POI 搜索存在旅行地点噪声。岳麓山结果包括住宅，橘子洲结果包括专用停车场。结果也包含景区、索道、入口等记录。Provider 返回 200 不表示所有行都适合旅行规划；本次没有将住宅或停车场加入行程。

## 4. 真实浏览器用户流程

Edge/Chrome headless 实际访问 `http://127.0.0.1:5173`，后端通过 `http://127.0.0.1:8000` 提供 API。

| 流程 | 结果 | 细节 |
| --- | --- | --- |
| 页面导航与地图 | `REAL_PASS` | `/explore`、`/itinerary`、`/route`、`/movement`、`/agents` 可访问。地图不止 SDK Script 成功，且实际创建 Map instance、marker、route overlay 并请求地图资源。 |
| 地点数据 | `REAL_PASS` | 从现有 AMap 来源的长沙地点中明确勾选岳麓山风景名胜区和橘子洲风景名胜区。 |
| 手动初始行程 | `REAL_PASS` | 浏览器创建活动版本 #1，实际调用 AMap walking route。该 API 初始手动创建语义会直接建立 active version。 |
| 手动修改候选 | `REAL_PASS` | 浏览器重排/修改生成候选版本；活动版本未被候选覆盖。首次请求暴露额外字段 422，修复后再次提交成功。验收将一个候选拒绝、另一个候选接受。接受后版本 #3 成为 active，旧活动版本保留在历史。 |
| 预算展示 | `REAL_PASS` | 行程页面实际显示长沙 CNY planning estimate、分类/每日明细和估算来源说明。没有把 estimate 说成商家报价。预算重新评估的详细边界由自动化测试验证，本次没有在真实 Provider 规划失败后继续发起新的 AI 预算流程。 |
| AI 对话式修改 | `MOCK_PASS` / `NOT_TESTED` | Phase 5 集成测试覆盖 Loop、候选和预算检查。Phase 8 没有用真实 LLM完成自然语言修改。 |
| Demo 方向移动与轨迹 | `REAL_PASS` | REST 实际移动写入 Mock 来源 TrailPoint。pause/resume 不产生点。teleport/reset 两点都是 `is_discontinuity=true`，Discovery 未因传送触发。轨迹清空后探索会话仍存在。 |
| 到达与剩余路线 | `REAL_PASS` | 绑定已有 itinerary 的 Teacher Demo 通过 `demo_manual` 产生 processed ArrivalEvent，仅完成当前首个 stop。真实 AMap routing 被调用，创建 `route_updated` 候选。候选未自动切换，验收后显式拒绝；active version 保留 completed/planned 状态。到达没有调用 Guide。 |
| 轨迹清空浏览器流程 | `REAL_PASS` | 浏览器预检首次真实发现 CORS 未允许 DELETE。修复后 OPTIONS 返回 200，点击清空后 UI 报告删除 1 点，服务端查询为 0。另一个会话的独立 TrailPoint 删除隔离已有自动化测试覆盖。 |
| Workflow Snapshot 刷新与清除 | `REAL_PASS` | 浏览器完成手动候选后保存脱敏快照。打开 Agent 页面、刷新后显示“已恢复的历史展示”，无 Loop invocation 时显示暂无 Loop 记录；没有重新调用 Agent/Tool。点击清除后快照 localStorage 为空，服务器候选和版本仍保留。 |
| Normal GPS | `NOT_TESTED` | 未用真实设备定位。Demo 和模拟位置只验证演示/API 路径，不能代替真实 GPS。 |
| 浏览器完整 AI 多日规划 | `REAL_FAIL` | 请求超时细节见 Provider 表。页面保留失败 Trace，未生成 AI 候选。 |

## 5. 数据库备份、Migration 与当前测试数据

Phase 8 开始时本地 SQLite 停在 `20261216_0008`，大小 311,296 bytes，SQLite integrity 为 `ok`。在操作前用 SQLite backup API 复制到：

`data/phase8_backup_20261217.sqlite3`

备份自身 integrity 为 `ok`、revision 为 `0008`，包含原先 3 Place 和 3 Provider Identity。复制到隔离文件的副本先执行 `0008 → 0009`，校验 schema 和 Place 数据保留后，才把本地库升级到 head。原库未重建、未清空，migration `20261216_0009` 只给 `itinerary_versions` 增加 nullable `budget_summary` JSON 字段。

当前本地数据库路径为 `data/city_quest.sqlite3`，状态如下：

| 数据 | 当前记录 |
| --- | ---: |
| Alembic revision | `20261216_0009` / head |
| SQLite integrity | `ok` |
| Place / Provider identity | 22 / 22 |
| Provider DiscoveryBatch / Discovery | 1 / 20 |
| Trip / Itinerary | 1 / 1 |
| ItineraryVersion | 5 |
| TrailPoint | 0 |
| ArrivalEvent | 1 |
| ExplorationSession | 2 |

Phase 8 增加了验收数据：20 个 Discovery 来源为真实 AMap Web Service，`is_mock=false`、状态为 `discovered`；它们没有自动成为行程地点。验收创建了一个两点 itinerary，使用真实 AMap 路线；进行了候选拒绝/接受，最后用 Demo 手动到达创建了到达事件和剩余路线候选，再拒绝该验收候选。最终 active version #4 的首站为 completed、第二站为 planned，后续版本保留为 rejected 历史。该数据留在本地库中，没有擅自删除。原始 Phase 8 备份是运行测试前的三地点状态，不含本阶段这些新增结果。

运行 `alembic current` 和 `alembic heads` 均显示 `20261216_0009 (head)`。`alembic check` 返回 `No new upgrade operations detected.`

## 6. 配置与运行

配置文件检查：根 `.env`、根 `.env.example`、`frontend/.env`、`frontend/.env.example` 均存在。只检查变量名称与 configured 状态，不在报告打印任何 key、security code、Base URL 的完整值或其它环境值。

| 设置 | 状态 |
| --- | --- |
| `CITYQUEST_PLACES_PROVIDER` | configured，AMap |
| `CITYQUEST_ROUTING_PROVIDER` | configured，AMap |
| `CITYQUEST_AMAP_WEB_SERVICE_KEY` | configured，值未输出 |
| `CITYQUEST_LLM_PROVIDER` | configured，OpenAI-compatible |
| `CITYQUEST_OPENAI_API_KEY` | configured，值未输出 |
| `CITYQUEST_OPENAI_MODEL` | configured，`gpt-6.2-sol` |
| `CITYQUEST_OPENAI_BASE_URL` | configured，完整值未输出 |
| `VITE_AMAP_JS_KEY` | configured，值未输出 |
| `VITE_AMAP_SECURITY_CODE` | configured，值未输出 |

实际 Provider timeout 设置：LLM 30 秒、最大有界重试 1 次；Super Agent 默认 8 轮、90 秒总时限、代码硬上限 180 秒；AMap Web Service 单次请求 10 秒、最大有界重试 2 次。超时失败没有可供 Adapter 记录的 HTTP status，因此以 `provider_timeout` 和 Loop terminal reason 分类。

按 README 启动：

```powershell
uv run alembic upgrade head
uv run uvicorn city_quest.main:app --host 127.0.0.1 --port 8000
```

另一终端：

```powershell
cd frontend
npm run dev
```

最终验收时 Uvicorn 实际启动。`GET /health/ready` HTTP 200，返回 `status=ready`、`database=ready`。`GET /openapi.json` HTTP 200，包含 AI itinerary planning 路径。浏览器真实发出的 DELETE CORS preflight 修复后 HTTP 200。

## 7. Agent、MCP、Skills 与代码讲解入口

真正有限的 Super Agent Loop 入口为 `city_quest/agents/orchestrator.py:SuperAgentOrchestrator.run()`。每轮重新请求结构化决策，按权限执行 Tool 或 child Agent，再将执行证据交给 `WorkflowCriticAgent`；findings 反馈至下一轮 context。当前配置为最多 8 轮、Loop 总时限 90 秒、hard max 180 秒。一次真实规划操作在 first decision 因 LLM timeout 失败；Mock 集成回归验证了 Critic finding 影响下一轮决策。

`ToolRegistry.execute()` 统一校验 schema、权限、timeout 并记录 origin。`MCPToolBridge` 用官方 MCP SDK stdio session 发现/调用远端工具并保持 `origin=mcp`，但 FastAPI 默认关闭 MCP bridge；standalone Server 当前只提供 Provider readiness。SkillsLoader 读取经过 frontmatter/Agent scope 校验的 Markdown 约束文本，Skill 不是执行工具。

完整模块分层、具体函数、ORM 关系和流程时序在 `docs/CODE_WALKTHROUGH.md`。架构图、答辩问题与演示稿在 `docs/DEFENSE_GUIDE.md`。README 包含环境安装、迁移、启动、测试及关键文档入口。

## 8. 最终自动化验证

最终代码状态实际执行：

| 检查 | 实际结果 |
| --- | --- |
| Full pytest | **162 passed，0 failed**。 |
| CORS DELETE 预检专项 | 1 passed；测试覆盖 POST 与 DELETE。 |
| Node Workflow Snapshot | 2 passed，0 failed。 |
| TypeScript | `npm run check` 通过。 |
| 前端构建 | `npm run build` 成功，Vite production build 完成。 |
| Python compileall | `uv run python -m compileall -q city_quest alembic tests` 通过。 |
| Migration current/head/check | current=head `20261216_0009`，schema check clean。 |
| Health/OpenAPI | `/health/ready` HTTP 200；`/openapi.json` HTTP 200。 |
| E1–E3、GPS/Demo、Arrival、Discovery、Budget、Loop、MCP | 由全量 pytest 的 162 个真实执行用例覆盖；涉及外部结果的测试显式标注 Mock。 |

## 9. 暂不实现、未验证与后续限制

- 完整真实 LLM 多日规划：`REAL_FAIL`，首轮 decision Provider timeout。本次已限制请求次数，不再重复消耗额度。需要在模型服务稳定、可接受额度和时限的场景重新进行人工验收。
- 真实实体 GPS：未用真实硬件验证。前端只能提交客户端位置；服务端不宣称验证了硬件源。
- Discovery POI 质量：真实 AMap 搜索可能返回设施/住宅，应在用户选择前进一步限制候选类别/噪声。
- 照片 Provider、Guide/知识检索、服务端 workflow history、用户认证、SSE 进度和非步行路线均未实现。
- 本机不是 Git working tree，无法用 `git status`/diff 做仓库级变更归因。修改文件以本阶段实际实施列表为准。
- 真实 Providers 测试在运行时从 `.env` 读取 key；本报告、代码和测试输出均未包含这些值。旧 Decision Time Machine 目录没有被本阶段命令写入或调用。

## 10. 阶段结束

Phase 8 交付文件：`docs/FINAL_ACCEPTANCE_REPORT.md`、`docs/CODE_WALKTHROUGH.md`、`docs/DEFENSE_GUIDE.md`，以及更新的 `README.md`、`docs/ARCHITECTURE.md`、`docs/PROVIDER_CONFIGURATION.md`。不自动进入 Phase 9，等待人工最终审核。

## Phase 11 当前最终验收补充（2026-12-18）

本文件前半部分保留 Phase 8 历史记录。当前代码已经继续完成 Phase 9 和 Phase 10，因此阅读最终状态时以本节、`docs/PHASE_9_REPORT.md`、`docs/PHASE_10_REPORT.md` 和 `docs/DEEPSEEK_FULL_PLANNING_RETEST_REPORT.md` 为准。

### 当前真实 Provider 结果

| 能力 | 当前结论 | 证据 |
| --- | --- | --- |
| AMap POI | 已通过真实验收 | 多次 HTTP 200，`is_mock=false` |
| AMap Walking Route | 已通过真实验收 | 多次真实路线 Tool 成功，返回 Provider 距离、耗时和几何 |
| DeepSeek 单项结构化 Agent | 已通过真实验收 | Super Agent、Discovery Agent、WorkflowCriticAgent 单项请求通过 |
| DeepSeek 修复后完整规划 | 曾真实成功，也有负载波动 | 曾记录约 44.339 秒成功候选。Phase 11 新一次隔离请求因 WorkflowCritic 返回缺少 `accepted` 字段失败 |
| 地图点击传送 | 已通过真实浏览器验收 | Explore 首次点击创建探索会话，随后两次点击调用 `/demo/teleport` |
| 搜索隔离 | 已通过真实浏览器验收 | 搜索后 Marker 点击打开地点详情且未触发探索 POST |
| 实体 GPS | 未验证 | 没有真实手机或浏览器硬件定位授权环境 |
| AI 景点解释 | 仅代码和页面边界核对 | 当前 Guide 页面没有知识检索 REST API |

### Phase 11 新增真实完整规划结果

使用临时 SQLite、当前 DeepSeek 和 AMap Provider、固定长沙两日输入执行原始 `/api/v1/itineraries/ai-plan`。本次完成了 Super Agent、Discovery、真实 POI、Route Agent 和多次真实路线 Tool，但在最终 WorkflowCriticAgent 结构化解析处失败。Provider 返回对象缺少 `WorkflowReview.accepted` 字段，Adapter 分类为 `invalid_provider_response`，总耗时约 71.926 秒，没有生成 candidate。该结果记录为 `REAL_FAIL`，没有修改 Adapter 迁就模型，也没有伪造候选。

### 当前自动化结果

- 全量 pytest：167 passed。
- TypeScript 检查和前端生产构建：通过。
- Python compileall：通过。
- `alembic check`：`No new upgrade operations detected.`
- Migration current/head：`20261216_0009`。
- Git 元数据：当前目录没有 Git repository，无法提供 commit 或仓库级 diff。

### Phase 11 结论

产品主线已经完成真实 Provider 和真实浏览器分段验收。完整 DeepSeek 规划具有成功证据，但当前 Provider 输出存在结构化稳定性问题，因此最终状态应表述为“核心流程曾真实成功，当前重复验收存在 Provider 结构化响应失败”。项目适合答辩展示已成功的隔离规划记录，同时应主动说明本次重测失败和实体 GPS、Guide 知识检索等未验证边界。
