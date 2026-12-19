# CITY QUEST 课程演示与答辩指南

## 1. 项目介绍

CITY QUEST 是一个面向城市探索的 AI 行程规划系统。用户可以搜索地点、生成多日行程建议、查看高德步行路线，并用确认后的版本管理修改；移动端页面还支持客户端报告位置、明确标记的教师 Demo、轨迹和行程到达进度。项目使用有限 Super Agent Loop 调度已有 Agent 和受权限控制的 Tool，同时把路线、坐标和行程约束交给确定性服务处理。用户能够检查并确认候选方案，模型不能直接改活动行程或编造地图事实。

## 2. 系统架构图

### 系统整体

```mermaid
flowchart LR
    Browser[React / TypeScript] --> REST[FastAPI REST]
    REST --> ProductFlow[Planning / Revision / Route Workflows]
    ProductFlow --> Loop[Bounded Super Agent Loop]
    Loop --> Discovery[Discovery Agent]
    Loop --> Route[Route Agent]
    Loop --> Critic[Workflow Critic]
    Loop --> Registry[Tool Registry]
    ProductFlow --> Deterministic[Itinerary / Exploration / Arrival Services]
    Registry --> Deterministic
    Registry --> MCPClient[Optional MCP Client]
    MCPClient <-->|official MCP stdio| MCPServer[Standalone MCP Server]
    Deterministic --> Repositories[Repositories]
    Repositories --> SQLite[(SQLite)]
    Registry --> Providers[Places / Routing Tools]
    Providers --> AMap[AMap Web Service]
    Loop --> LLM[OpenAI-compatible Provider]
    Browser --> AMapJS[AMap JavaScript SDK]
```

### Agent Loop 时序

```mermaid
sequenceDiagram
    participant S as Super Agent
    participant L as LLM structured Provider
    participant A as Discovery/Route Agent
    participant T as Tool Registry
    participant P as Places/Routing Provider
    participant C as WorkflowCriticAgent
    loop 最多 max_iterations，且受总时限约束
        S->>L: 当前 state、上轮 observation、Critic findings
        L-->>S: schema-validated 下一步决策
        alt 调 Agent
            S->>A: 授权 child workflow
            A->>T: 已注册工具和结构化参数
            T->>P: 外部 Provider 请求
            P-->>T: 规范化结果和 provenance
            T-->>A: schema-validated Tool result
            A-->>S: child execution result
        else 调 Tool
            S->>T: 已授权名称和参数
            T-->>S: 结果、错误与 execution record
        else finish/fail
            S->>C: 审核执行证据
        end
        S->>C: 本轮结果、失败和调用记录
        C-->>S: findings 进入下轮决策 context
    end
    S-->>S: success / failed / timeout / cancelled / max_iterations
```

### Tool Registry 与 MCP

```mermaid
flowchart LR
    Agent[Agent decision] --> Registry[Tool Registry]
    Local[本地 Python Tool] --> Registry
    MCPServer[MCP Server tool list/call] --> Bridge[MCPToolBridge]
    Bridge --> Registry
    Registry --> Schema[输入与输出 Schema]
    Schema --> Permission[权限和允许名称]
    Permission --> Timeout[执行 timeout]
    Timeout --> Record[真实执行记录与 origin]
    Record --> Handler[已注册 handler]
```

### 初始规划

```mermaid
flowchart TD
    Request[用户旅行需求] --> Loop[Super Agent Loop]
    Loop -->|search topic| Discovery[Discovery Agent]
    Discovery --> SearchTool[search_travel_places Tool]
    SearchTool --> Places[Places Provider]
    Places --> Filter[只保留 Provider 返回 ID]
    Loop -->|安排地点| Route[Route Agent]
    Route --> WalkingTool[walking route Tool]
    WalkingTool --> Routing[AMap Routing Provider]
    Filter --> Critic[WorkflowCriticAgent]
    Routing --> Critic
    Critic -->|findings 影响下一轮| Loop
    Critic -->|deterministic invariants| Candidate[候选 ItineraryVersion]
    Candidate --> Confirm{用户接受?}
    Confirm -->|接受| Active[切换活动版本]
    Confirm -->|拒绝| Keep[保留旧活动版本]
```

### 行程候选版本

```mermaid
stateDiagram-v2
    [*] --> active: 初始创建
    active --> candidate: proposal / AI / manual edit
    candidate --> active: 用户接受并检查 revision
    candidate --> rejected: 用户拒绝
    active --> active: 拒绝后活动版本保留
    active --> candidate: undo 创建新版本
```

拒绝后 candidate 行保留为历史拒绝版本。Undo 同样创建新版本，不删除审计历史。

### GPS 到达与动态重规划

```mermaid
flowchart LR
    Position[客户端报告位置] --> Validate[坐标/新鲜度/精度/revision]
    Validate --> Trail[位置与 TrailPoint 原子写入]
    Trail --> Continuous{连续且有效 GPS?}
    Continuous -->|否| Skip[不作自动到达判定]
    Continuous -->|是| Fence[WGS84 Geodesic Geofence]
    Fence --> Target{当前活动版本目标景点在范围内?}
    Target -->|否| NoArrival[不创建完成事件]
    Target -->|是| Event[ArrivalEvent 幂等事务 + stop completed]
    Event --> Route[Route workflow 只规划剩余景点]
    Route --> Candidate[候选路线版本]
    Candidate --> Confirm[用户确认后切换活动路线]
```

## 3. 核心技术问题与简答

### 为什么使用 Multi-Agent？

将搜索、路线安排和执行证据审查分成有明确输入输出边界的任务，Super Agent 根据当前结果决定下一步。确定性不变量仍由 Service 检查，Agent 分工不等于让每个 Agent 都调用模型。

### Super Agent 与子 Agent 有什么区别？

Super Agent 每轮通过结构化模型决策选择下一动作。Discovery/Route Agent 执行被允许的领域子任务并返回 schema 化结果。子 Agent 不直接写数据库，也不越过 Tool Registry。

### 为什么必须有 Agent Loop？

实际搜索结果会影响下一步。若 Critic 发现地点不足或路线证据有缺口，Super Agent 能看到 findings 并继续搜索、调整或失败。当前 `SuperAgentOrchestrator.run()` 每轮重新请求 LLM 决策，含 max iteration、deadline 和 terminal state。

### Agent Loop 与普通工作流有什么区别？

固定工作流预先排列操作。这里每轮动作由模型基于状态重新选择，工具/Agent 结果和 Critic feedback 会改变下一轮上下文。它仍受允许动作、schema、权限和迭代边界限制。

### Critic 做什么？

`WorkflowCriticAgent` 审查 Loop 执行证据并提供下一轮 findings。`RouteCritic` 以确定性代码验证路线/stop 约束。模型 review 不能替代业务不变量。

### 为什么需要 Tool Registry？

模型只获得当前任务被允许的 Tool 清单。Registry 在执行前校验名称、权限和参数，在执行后校验输出，并记录 origin、Mock 和状态。

### MCP 解决什么问题？

MCP 是服务进程之间发现和调用工具的协议。它允许通过 SDK 连接外部 Server。CITY QUEST 的 MCP 默认关闭，Server 当前只有 readiness Tool，不代表产品 API 默认接入 MCP。

### MCP 与普通函数调用有什么区别？

本地 Tool 调用注册在进程内的 Python handler。MCP Tool 经官方 MCP SDK transport/session 连接远端进程并调用协议方法。两种都进入 Registry 权限边界，但 provenance origin 保持不同。

### Skill 和 Tool 有什么区别？

Skill 是带 frontmatter 的 Markdown 行为规范，经 SkillsLoader 注入模型 instructions。Tool 是具备 schema、权限和 handler 的可执行能力。Skill 本身不会执行 Python。

### 为什么使用 Provider Adapter？

业务服务依赖 Places/Routing/LLM 协议，而不是直接构造供应商 SDK 请求。Adapter 负责参数映射、坐标转换、错误、重试、超时和来源记录。

### 为什么路线距离不能由 LLM 编造？

路线距离、耗时和几何是外部可验证事实。只有 Routing Provider 响应才写入路线。缺少数据就标为 unavailable，模型不能用两点直线代替步行路线。

### 为什么行程使用候选版本？

规划和修改结果可能包含错误。不可变候选让用户看到变化并明确接受，当前 active 版本在确认前保持不变。revision 检查防止陈旧并发写入覆盖新版。

### 为什么 GPS 到达使用 Geofence？

距离需经过坐标系标准化并按 Place 半径确定性计算。Normal GPS 还要考虑精度和时间；Demo teleport/discontinuity 不应制造到达事件。

### 为什么 Demo 保留 Mock 标记？

避免教师控制的演示坐标被误认为真实设备位置或 Provider 数据。每个位置和路线结果都能识别来源。

### 为什么 Workflow Snapshot 不等于服务端历史？

Phase 6 Snapshot 仅保存在当前浏览器 localStorage，只用于恢复最近一次展示。它不会持久化工作流到服务端，也不会重新运行 Agent/Tool。

## 4. 可能追问的问题

### 1. Loop 最多运行几轮？

默认 `CITYQUEST_SUPER_AGENT_MAX_ITERATIONS=8`，配置硬上限也是 8。单任务可请求更低的 max，不可突破 Runtime 上限。

### 2. Loop 什么情况下结束？

模型 finish 且 Critic 接受、模型 fail、Provider/Agent 失败、总 timeout、取消、达到最大轮数，或重复动作被阻止后终止。每种都会写入 terminal reason 和 trace。

### 3. Critic findings 如何反馈？

Loop 把 finding 放入 `AgentLoopState.critic_findings` 和当前 context 的 last observation。下一轮 structured decision 会收到状态摘要及 findings。

### 4. 每轮是否都调用 LLM？

Super Agent 每轮都请求一次结构化决策。WorkflowCriticAgent 也在执行步骤后审查执行证据。外部 provider 会有独立的 HTTP timeout/retry。

### 5. 真实 LLM 是否完成整个多日规划？

Phase 8 一次最小结构化 LLM 请求真实通过，耗时约 4.2 秒、Pydantic schema 有效。一次真实多日规划请求在第 1 轮决策重试后以 `provider_timeout` 失败，约 60 秒；未生成候选。Mock 自动化测试通过不能替代这次真实失败。

### 6. MCP 是否接到所有产品请求？

没有。`AgentRuntime` 默认 `enable_mcp=False`。独立 MCP Client/Server 和 stdio 协议测试存在，HTTP 产品 Runtime 未默认启动 bridge。Server 目前只导出 provider readiness。

### 7. Tool 权限在哪里校验？

Super Agent 构造 task 时限制 permissions 和 allowed tool names；ToolCallingAgent 决策前只展示可用工具；Registry execute 再校验注册、权限、输入、超时和输出。

### 8. Skill 如何进入模型？

`SkillsLoader` 解析 Markdown frontmatter、enabled 状态和 Agent scope。`BaseAgent.run()` 把匹配的 Markdown 内容加入结构化 generation 请求 instructions。

### 9. 本地 Tool 和 MCP Tool 如何区分？

本地 Tool 直接在当前进程运行已注册 handler，MCP Tool 经远端 stdio session call。Execution record 的 `origin` 分别记录 local/mcp。

### 10. AMap 真实验收是什么结果？

Phase 8 对关键词 岳麓山、橘子洲各发起一次真实 POI 查询，`is_mock=false`。另发起一次真实步行路径，返回 4,470 m、3,576 s、19 steps 和 173 个 GCJ02 几何点。POI 返回含住宅及停车设施噪声，需由搜索/类别筛选处理。

### 11. 公交、驾车路线是否可用？

初始多日规划只对 walking 调用现有高德路线 Provider。其他偏好保留为 unsupported route calculation，不返回编造的路线距离和几何。

### 13. 景点照片从哪里来？

当前未接入可靠且有授权信息的真实景点照片 Provider。详情页用明确占位，不把 AMap 酒店 photos 字段当景点照片。

### 14. 工作流历史是否存在服务器数据库？

没有。Loop Trace 在本次响应里返回。最近一次脱敏展示快照保存在浏览器 localStorage，可清除；它不支持服务器恢复执行。

### 15. Normal 模式真的验证了硬件 GPS 吗？

后端接收浏览器客户端报告坐标、精度和采集时间，但无法证明坐标来自真实硬件。本次没有实体设备 GPS 验证，Teacher Demo 不替代真实 GPS 验收。

### 16. Demo teleport 会不会画跨城路线？

teleport/reset 写入 discontinuity 标记。前端地图轨迹按该标记分段，不把相邻断点连接成正常移动线。

### 17. 到达是否自动讲解？

否。到达只处理 ArrivalEvent、行程进度和待确认剩余路线候选，不调用 Guide，不自动展示长篇介绍或播放语音。

### 18. Discovery 会自动把地点放入行程吗？

不会。Discovery 状态初始为 discovered。用户明确选择后记录 selection，再通过行程 workflow 创建候选。

### 19. 用户拒绝候选会怎样？

候选被标为 rejected 并保留历史；当前 active 版本不变。相关 REST 和 Service 由 expected revision 防并发覆盖。

### 20. 为什么不是所有 Agent 都总会运行？

Agent 是按任务和 Super Agent 决策分派。Trace 只列出实际 invocation。Discovery/Route workflow 的确定性服务路径也不应展示成未发生的 LLM Agent 调用。

### 21. 坐标系如何处理？

地点存储规范化坐标并保留 coordinate system/source provenance。AMap Web Service 请求使用 GCJ-02；使用共享 `CoordinateTransformer` 转换 WGS84/BD09。所有输入必须携带坐标系。

### 22. 数据库 Migration 如何保证安全？

Schema 变化由 Alembic 迁移，历史 migration 不修改。Phase 8 先备份本地库，在备份/隔离副本运行 0009 并检查 integrity、数据计数、schema check 后才升级本地数据。

### 23. 本地验收数据库有哪些数据？

本阶段开始时数据库有 3 个 Place 和 3 个 Provider Identity，无 Trip/Itinerary/Version。浏览器手动路线验收创建了一个活动行程候选流程，最终结果及其候选状态在验收报告说明。数据库已经备份到 `data/phase8_backup_20261217.sqlite3`。

### 24. 地图验收如何确认不是只有 SDK 成功？

Edge headless 实际打开 `/route`，检查 AMap API、地图容器尺寸、marker、route layer，并观察 AMap/Autonavi 资源响应状态。加载 SDK script 本身不足以判定 map render 通过。

### 25. 项目接下来最大的限制是什么？

本次真实完整 LLM 规划超时失败；地点搜索结果仍需抑制停车场/非景点候选；没有真实 GPS 设备端验证、照片 Provider、Guide/知识检索、服务端 workflow history 和身份认证。

## 5. 8–12 分钟演示脚本

演示前：后端已升级至 head，`.env` Provider 变量已在本机配置，前端 `.env` 有独立 AMap JS key/security code。使用已有真实 Place 数据。真实 LLM 不稳定时优先展示明确 Mock 的 Phase 3 测试证据，不把 Mock 说成线上结果。

### 0:00–0:45 项目介绍

说明 CITY QUEST 的目标和主链路。强调模型负责决策，Provider/确定性 Service 提供地图与业务事实，候选必须确认。

### 0:45–1:30 首页与导航

打开首页，走访探索、行程、Agent、收藏页面。说明它们是 React 页面和同一 API Client。

### 1:30–2:15 地图

进入 `/explore` 或 `/route`。展示真实浏览器 AMap SDK 已初始化、地点 marker 和活动路线。说明路线几何来自 AMap response，坐标为 GCJ-02。

### 2:15–3:15 旅行需求

在行程页填写目的地、日期、人数和兴趣。线上 LLM 可用时提交一次；如果决策超时，不连续重试，转入 Mock 流程演示并标明 Mock。

### 3:15–4:15 Agent Loop

打开 Agent 页和 Trace。讲解 iteration、decision、tool/agent invocation、Critic feedback、terminal reason 和 max iteration。展示 Mock 测试如何让 Critic finding 改变下一轮搜索决策。

### 4:15–5:00 多日候选

展示候选版本、按日地点和 Provider 路线事实。候选保持 pending，明确点击接受才生效。

### 5:00–5:50 行程修改

使用已存在 itinerary 调整顺序或停留安排，保存待确认版本。展示版本差异、Provider route 重算和活动版本不被候选覆盖。可分别拒绝和接受两个候选。

### 5:50–6:40 地图探索与 Demo 移动

从候选行程卡点击“进入地图探索”。在 Explore 地图空白区域点击一次，系统创建 Teacher Demo 会话；继续点击两次，观察 `/demo/teleport` 请求、当前位置标记、附近发现和 Demo/discontinuity 来源。点击地点 Marker 只打开详情，不触发传送。需要展示轨迹回放、暂停/恢复、重置或手动到达时，再进入“轨迹与到达详情”页面。Normal 会话仍使用浏览器 GPS，点击地图不会改写真实定位。

### 6:40–7:20 到达

教师手动触发当前目标景点到达。展示 ArrivalEvent、Stop 状态和剩余路线候选；说明到达不会自动调用 Guide。

### 7:20–8:00 轨迹清空与 Snapshot

清除轨迹，展示后端删除确认后前端清空。刷新 Agent 页面展示本地恢复快照，再清除本地展示，说明这不是服务器工作流历史。

### 8:00–10:30 代码讲解

从 `main.py` → `runtime.py` → `agents/orchestrator.py` → `tools/registry.py` → `trip_planning.py` → `services/itineraries.py` → Provider adapter → ORM/Migration。使用 `docs/CODE_WALKTHROUGH.md` 时序图说明数据和控制边界。

### 10:30–11:30 总结与限制

总结 Loop、Registry、候选版本、真实路线和来源标记。主动说明 DeepSeek 完整规划曾在隔离环境真实成功，但 Phase 11 重测出现 WorkflowReview 缺少 `accepted` 的 Provider 结构化响应失败；无照片 Provider、Guide 知识检索、服务端历史和实体 GPS 验证。

### 备用演示

用 `uv run pytest -q tests/integration/test_ai_trip_planning.py` 运行带显式 `is_mock=true` 的自动化流程，展示可复现的多日候选和 Critic redecision。再用全量测试报告说明业务约束。屏幕和口头均标注 Mock，不与真实 API 结果混为一谈。

