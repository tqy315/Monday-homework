# CITY QUEST 代码阅读指南

本指南按当前源码调用关系说明系统。源码路径以项目根目录 `city-quest/` 为基准；Agent Loop、业务 Workflow 和普通 REST 流程是不同的执行路径。

> 当前状态说明：Phase 11 复核发现部分 Phase 8 结论属于历史快照。地图点击传送、Phase 9 搜索隔离和 DeepSeek 真实规划的最新状态分别见 `docs/PHASE_10_REPORT.md`、`docs/PHASE_9_REPORT.md` 和 `docs/FINAL_ACCEPTANCE_REPORT.md`。

## 0. 答辩先讲主线

用户提交旅行需求后，`POST /api/v1/itineraries/ai-plan` 在 `city_quest/api/itineraries.py:create_ai_trip_plan()` 创建 `AITripPlanningWorkflow`。`AITripPlanningWorkflow.run()` 组装 `AgentTask`，把任务交给 `SuperAgentOrchestrator.run()`。Orchestrator 每轮调用 `ToolCallingAgent.decide_next()`，再执行 Discovery/Route child handler，最后调用 `WorkflowCriticAgent` 审核证据。成功后 `ItineraryService.create_ai_trip_candidate()` 写入 candidate，活动版本仍等待用户确认。

地图主线在 `frontend/src/pages/ExplorePage.tsx`。`AmapView` 监听空白地图点击并回传 GCJ-02 点。没有会话时调用 `api.createExploration("teacher_demo", ...)`，已有 Demo 会话时调用 `api.demoTeleport(...)`。后端 `ExplorationTrackingService.teleport_demo()` → `ExplorationService.teleport_demo()` 通过统一保存流程写入 Demo 来源和 discontinuity TrailPoint，再运行附近发现。

## 1. 目录职责与调用关系

| 目录 | 谁调用它 | 它调用谁 | 职责边界 |
| --- | --- | --- | --- |
| `city_quest/api` | React API Client、HTTP 客户端 | Service、Runtime workflow、Repository 查询 | Pydantic 输入验证、调用业务入口、返回 schema。Router 不负责距离计算或 ORM 状态机。 |
| `city_quest/core` | API、Runtime、Provider 和 Service | Pydantic Settings、日志、异常类型 | Settings、错误码、Request ID 和日志中间件。没有多用户身份认证。 |
| `city_quest/domain` | API、Service、Agent、Provider | Pydantic、确定性计算库 | 请求/响应 Schema、领域状态和规则，如 `distance_m()`。不直接访问数据库或外部网络。 |
| `city_quest/db` | Repository、Alembic | SQLAlchemy | ORM metadata、engine 和 session。没有业务流程编排。 |
| `city_quest/repositories` | Service、少量只读 API | SQLAlchemy ORM | SQLAlchemy 查询和持久化边界。事务通常由 Service 管理。 |
| `city_quest/services` | API、Agent Workflow 和其他 Service | Repository、Provider、领域规则 | 确定性业务规则、事务、行程保护、位置、发现、到达和轨迹。Agent 不直接改 ORM。 |
| `city_quest/agents` | FastAPI API 通过 `AgentRuntime` 构造 | LLM Provider、Tool Registry、Service、Route/Discovery Workflow | 有界 Loop 决策和产品流程。业务 Agent 输出受 schema 和来源约束。 |
| `city_quest/tools` | Agent/Workflow | Service 或 Provider adapter | Tool 定义、参数/结果 schema、权限、超时、记录和执行。不是任意 Python 代码执行器。 |
| `city_quest/mcp` | `AgentRuntime` 显式配置时、独立 MCP Server 进程 | 官方 Python MCP SDK、Registry | stdio Client 会发现远端工具并包装为 `origin=mcp` Tool。Standalone Server 只提供 Provider readiness。HTTP 应用默认不启用 MCP。 |
| `city_quest/providers` | Service、Tool 和 Runtime factory | AMap HTTP API、OpenAI-compatible API、坐标转换 | 隔离供应商接口、规范化结果、错误分类、超时/重试、调用预算和 Mock provenance。Knowledge 目前只有 Protocol。 |
| `city_quest/skills` | `BaseAgent`/`SkillsLoader` | 文件系统、YAML parser | 加载启用的 Markdown Skill 与 frontmatter。Skill 是指令文本，不执行代码。 |
| `frontend/src` | 浏览器 | REST API、AMap JS SDK | React 页面与浏览器状态。服务器行程、发现、位置和轨迹才是持久业务事实。 |
| `alembic/versions` | Alembic CLI | SQLAlchemy metadata 和 SQLite | 不可变的历史 schema 迁移，当前 head 为 `20261216_0009`。 |
| `tests` | pytest/Node test runner | 临时 SQLite、显式 Mock 和 MCP 子进程 | 验证 schema、业务约束、Provider contract、工作流和浏览器快照序列化。Mock 运行不代表线上 Provider。 |

目前没有 `api/v1` 子目录、SSE、Outbox、后台 worker、Guide Agent、知识检索服务或服务端工作流历史表。

## 2. 后端启动与依赖装配

运行命令：

```powershell
uv run alembic upgrade head
uv run uvicorn city_quest.main:app --host 127.0.0.1 --port 8000
```

`city_quest/main.py:create_app()` 读取缓存后的 Settings，设置日志，创建 SQLAlchemy Engine 和 `AgentRuntime`，注册健康、Places、Coordinates、Itinerary、Exploration 路由，添加 Request ID/CORS 中间件并安装统一错误 Handler。Lifespan 关闭 Agent Runtime 的 Provider client 和数据库 Engine。

`city_quest/core/config.py:Settings` 使用 `CITYQUEST_` 环境变量前缀，项目根 `.env` 是本地配置来源。`city_quest/db/session.py` 从 Settings 创建 SQLite engine/session factory。Alembic 从同一个 Settings 解析数据库路径。

`city_quest/runtime.py:AgentRuntime` 根据 Settings 构造 LLM、Places、Routing Provider、默认 Tool Registry、SkillsLoader 和 SuperAgentOrchestrator。MCP 的 `enable_mcp` 默认 false。它的 `build_trip_planning_workflow()`、`build_itinerary_revision_workflow()`、`build_itinerary_workflow()` 为具体 SQLAlchemy Session 建立短生命周期业务 workflow。

## 3. 核心运行时类

### `SuperAgentOrchestrator`

位置：`city_quest/agents/orchestrator.py`

`run(task, agents, cancel_event)` 建立 `AgentLoopState`、截止时间、权限受限的 `AgentExecutionContext` 和执行 Trace。每轮由 ToolCallingAgent 向 Provider 要求结构化 `SuperAgentDecision`，可选择 `call_tool`、`call_agent`、`finish`、`fail`。被调用对象的结构化结果进入 state，随后 `WorkflowCriticAgent` 审核当前证据。下一轮决策上下文包括上次 observation 和 Critic findings。Loop 在 finish 被接受后成功结束，在失败、取消、超时、重复动作或最大迭代时按明确 terminal reason 退出。

设置上限由 `Settings.super_agent_max_iterations` 和 `super_agent_max_seconds` 控制。代码硬上限是 8 次迭代和 180 秒总时长，默认 8 次、90 秒。HTTP Provider 自身使用独立 timeout 和有限重试，Loop 总期限依然约束整体执行。

### `AgentRuntime`

位置：`city_quest/runtime.py`

组合供应商、单一 Registry、Skills、Loop 和按需 MCP bridge。Factory 方法连接稳定运行时能力与绑定数据库 Session 的产品 workflow，避免把长期共享对象和每请求 SQLAlchemy Session 混在一起。

### `ToolRegistry`

位置：`city_quest/tools/registry.py`

`register()` 接受 ToolDefinition，包括唯一名称、说明、输入和输出 Pydantic schema、权限、超时、origin、Mock 标志及异步 handler。`describe_available()` 仅暴露当前 permissions 和允许名单都满足的工具。`execute()` 先检查已注册名称与权限，再校验输入、以 timeout 执行 handler、校验输出并生成 ToolExecutionRecord。Agent 只能请求 Registry 工具，不能让模型选择 Python 函数、执行代码或访问 DB Session。

本地 Tool 是注册的 Python handler，记录 `origin=local`。MCP Tool 通过 SDK 远程协议调用，记录 `origin=mcp`。二者可以共用权限边界，但来源身份不混淆。

### `WorkflowCriticAgent` 与 `RouteCritic`

`WorkflowCriticAgent` 位于 `city_quest/agents/implementations.py`，是 LLM structured-output 调用，审查每轮 Loop 执行记录和错误，并把 findings 返回 Super Agent。它关注本次任务的证据是否足以继续或结束。

`RouteCritic` 位于 `city_quest/agents/routes.py`，用确定性代码校验候选的停靠点、保护状态、Provider 路线段和有效几何。它不能通过模型文字覆盖业务不变量。两个 Critic 输入和安全职责不同。

### `DiscoveryAgent` 与 `RouteAgent`

`DiscoveryAgent` 在 `city_quest/agents/discovery.py`。在 DiscoveryWorkflow 中，它只解释/筛选 Registry Tool 返回的地点 ID，不能创造候选 ID 或计算空间距离。移动触发链当前直接调用确定性 `DiscoveryService`，不会每次移动都调用 Discovery Agent。

`RouteAgent` 和 `ItinerarySuperAgent` 位于 `city_quest/agents/routes.py`。该产品 Route Workflow 会检查用户选择，调用确定性 RoutePlanningService 和 walking route Tool，再由 RouteCritic 及 ItineraryService 产生待确认版本。E1-E3 此入口不是通用 LLM Super Agent Loop。多日 AI 规划和自然语言修改才把 Route Agent 作为可调度能力放入通用 Loop。

### `ItineraryService`

位置：`city_quest/services/itineraries.py`

创建版本候选时验证 source version、state revision、明确用户选择和 stop 不变量，写入不可变版本快照。accept/reject/undo 都受 revision 检查，接受时切换 active，拒绝保留原 active，undo 创建新版本而不是删除历史。数据库 partial unique index 确保每个行程至多一个 active 和一个 candidate。

### `DiscoveryService`、`ExplorationTrackingService`、`TrailService`

`DiscoveryService` 使用共享坐标和 geodesic 规则决定移动阈值、冷却、缓存/幂等和 discovered 状态，然后才调用 Places Provider。

`ExplorationTrackingService` 通过 `ExplorationService` 接收 Normal/Demo 位置更新，并与 `TrailService` 共用同一数据库事务。Session revision 与 TrailPoint 成功提交后才运行 Discovery。Provider 失败不会回滚已确认的位置和轨迹。

`TrailService.append_in_transaction()` 使用 Repository 追加稳定 sequence 的点；discontinuity 保留为断线点。清空只按探索 Session 删除 TrailPoint，Service 成功 commit 后才返回删除数。

### `ArrivalService`

位置：`city_quest/services/arrivals.py`

`GeofenceService` 将用户和地点坐标转换到 WGS84 后用 `domain.discovery.distance_m()` 测量。Normal GPS 必须新鲜、来源为客户端报告 GPS，并把 accuracy 加到范围校验。Discontinuity、非 GPS、过期输入拒绝自动到达。ArrivalService 仅处理 active version 当前目标 stop，ArrivalEvent 与完成状态在事务中幂等写入。只有这之后才按现有 E3 机制创建剩余路线候选，仍需用户确认；不会调用 Guide 或自动介绍景点。

## 4. Provider、Tool 和 Skill

- `city_quest/providers/places/amap.py:AmapPlacesProvider` 适配 AMap Web Service POI 请求，返回 Provider ID、地址、类别、标记为 GCJ02 的坐标和 source。类别/地址只是供应商返回值，结果仍需用户或后续规则确认是否适合作为景点。
- `city_quest/providers/routing/amap.py:AmapWalkingRoutingProvider` 只支持 walking，将 WGS84/BD09 输入转成 GCJ02，解析响应总距离、总秒数、step 和真实 polyline。几何不可用时为 null，不接起终点直线。
- `city_quest/providers/llm/openai_adapter.py:OpenAIProvider.generate_structured()` 使用 OpenAI-compatible SDK structured parser，将结果再经 Pydantic 校验。Adapter 负责 timeout、有限重试和错误分类，调用记录不保留完整 prompt/key。
- `city_quest/tools/defaults.py` 和 `city_quest/agents/trip_planning.py`、`itinerary_modifications.py`、`routes.py` 注册具体 Tool。Tool 的 schema 和权限是模型决策与实际副作用之间的边界。
- `city_quest/mcp/client.py:MCPToolBridge.open()` 启动 stdio transport、初始化 ClientSession、调用 `list_tools()`，将远端 schema 包装后注册到共享 Registry。关闭时关闭 session 和进程。`city_quest/mcp/server.py` 使用 FastMCP 独立导出 `get_provider_readiness`。
- `city_quest/skills/loader.py:SkillsLoader` 校验安全文件名、YAML metadata、语义版本、启用状态、Agent scope 和 Markdown 内容。`BaseAgent.run()` 将匹配 Skill 内容放入 structured-generation system instructions。Skill 不能调用 API，也不能替代 Tool。

## 5. 真实用户旅程调用图

```mermaid
sequenceDiagram
    actor User
    participant UI as React ItineraryPage
    participant API as FastAPI itineraries router
    participant WF as AITripPlanningWorkflow
    participant SA as SuperAgentOrchestrator
    participant LLM as OpenAI-compatible Adapter
    participant DA as DiscoveryAgent
    participant Reg as ToolRegistry
    participant POI as Places Provider
    participant RA as RouteAgent
    participant RouteTool as walking route Tool
    participant Routing as AMap Routing Provider
    participant Critic as WorkflowCriticAgent + deterministic checks
    participant DB as ItineraryService/SQLite

    User->>UI: destination, dates, travelers, interests
    UI->>API: POST /api/v1/itineraries/ai-plan
    API->>WF: build workflow for request Session
    WF->>SA: bounded task with allowed Agents/Tools
    loop each finite iteration
        SA->>LLM: structured next decision with state/findings
        LLM-->>SA: call Discovery, Route, finish or fail
        opt Discovery decision
            SA->>DA: selected topics and validated task context
            DA->>Reg: search_travel_places
            Reg->>POI: keyword POI request
            POI-->>Reg: normalized provider candidates
            Reg-->>DA: validated candidates and provenance
            DA-->>SA: selected IDs from returned candidate set
        end
        opt Route decision
            SA->>RA: found candidate places and trip constraints
            RA->>RouteTool: one walking leg per adjacent same-day pair
            RouteTool->>Reg: schema/permission/recorded execution
            Reg->>Routing: provider route request
            Routing-->>Reg: distance, time and polyline
            Reg-->>RA: RouteResponse
            RA-->>SA: dated candidate plan
        end
        SA->>Critic: decision evidence, tools, child results
        Critic-->>SA: findings included in next iteration
    end
    SA->>Critic: validate finish evidence
    SA->>DB: create candidate after deterministic guards
    DB-->>API: candidate + diff + trace
    API-->>UI: candidate remains pending
    User->>UI: explicit accept/reject
    UI->>API: confirmation with state_revision
    API->>DB: accept or reject candidate atomically
```

### 其他业务流程

- **AI 修改**：`POST /api/v1/itineraries/{id}/revisions/ai` → `ItineraryRevisionWorkflow.ai_revision()` 先把用户话语解析为 `ItineraryRevisionIntent`，Loop 决定澄清、Discovery/Route 行动，最终经 Route/Itinerary deterministic validation 后写候选。
- **手动修改**：`POST /api/v1/itineraries/{id}/revisions/manual` → `ManualItineraryRevisionRequest` 校验每日日期和 stops → RouteAgent 为同日相邻点重测路线 → 新 candidate；不会直接覆盖 active。
- **Normal 位置**：浏览器 Geolocation 报告 → `/explorations/{id}/position` → revision/freshness/accuracy 校验 → session+TrailPoint 事务提交 → discovery threshold/cooldown → AMap POI 或明确错误。硬件 GPS 来源不能由服务端证明。
- **Demo 位置**：显式 Teacher Demo → 后端基于步长确定性计算 → 与 Normal 共用 tracking/trail/discovery；pause/resume 无 TrailPoint，teleport/reset 产生 discontinuity 且不作普通发现触发。
- **到达**：Normal GPS Geofence 或明确 manual demo arrival → ArrivalEvent 幂等事务 → active itinerary 当前 stop 完成 → Route workflow 计算剩余路线候选 → 等待用户确认。不会自动调用 Guide。
- **清空轨迹**：MovementPage 先调用 session DELETE trail，服务端事务成功后才清 App 和地图状态。不会删除位置会话或行程。
- **Workflow Snapshot**：App 将最近一次 WorkflowResult 转成白名单、限长 localStorage snapshot。刷新只恢复展示数据，并从服务端重新校验候选状态，不会再次执行 Agent 或 Tool。

## 6. 数据库关系

下图依据 `city_quest/db/models/place.py`、`exploration.py`、`itinerary.py`、`arrival.py` 和 Alembic 0002–0009。

```mermaid
erDiagram
    PLACE ||--o{ PLACE_PROVIDER_IDENTITY : has
    PLACE ||--o{ PLACE_DISCOVERY : appears_in
    PLACE_DISCOVERY_BATCH ||--o{ PLACE_DISCOVERY : groups
    EXPLORATION_SESSION ||--o{ TRAIL_POINT : records
    EXPLORATION_SESSION ||--o{ ARRIVAL_EVENT : receives
    ITINERARY ||--o{ ITINERARY_VERSION : versions
    TRIP ||--o{ ITINERARY : contains
    ITINERARY_VERSION ||--o{ ITINERARY_STOP : snapshots
    ITINERARY_VERSION ||--o{ ROUTE_SEGMENT : routes
    PLACE ||--o{ ITINERARY_STOP : selected_as
    ITINERARY_STOP ||--o{ ROUTE_SEGMENT : connects
    ITINERARY_VERSION ||--o{ USER_CONFIRMATION : audited_by
    ITINERARY ||--o{ USER_PLACE_SELECTION : authorizes
    PLACE ||--o{ USER_PLACE_SELECTION : selected

    PLACE {
      string id PK
      string city_id
      string provider_name
      string provider_place_id
      float longitude
      float latitude
      string coordinate_system
    }
    PLACE_PROVIDER_IDENTITY {
      string provider_name PK
      string provider_place_id PK
      string place_id FK
    }
    PLACE_DISCOVERY_BATCH {
      string id PK
      string exploration_id
      string provider_name
      boolean is_mock
    }
    PLACE_DISCOVERY {
      string id PK
      string exploration_id
      string discovery_batch_id FK
      string place_id FK
      string status
    }
    EXPLORATION_SESSION {
      string id PK
      string itinerary_id FK
      string mode
      json current_position
      int state_revision
    }
    TRAIL_POINT {
      string id PK
      string exploration_session_id FK
      int sequence_number
      float longitude
      float latitude
      string coordinate_system
      boolean is_discontinuity
    }
    TRIP {
      string id PK
      string city_id
      string status
    }
    ITINERARY {
      string id PK
      string trip_id FK
      int state_revision
    }
    ITINERARY_VERSION {
      string id PK
      string itinerary_id FK
      int version_number
      string status
      json daily_plan
    }
    ITINERARY_STOP {
      string id PK
      string itinerary_version_id FK
      string place_id FK
      int sequence_number
      string status
      boolean is_locked
      boolean original_user_selection
    }
    ROUTE_SEGMENT {
      string id PK
      string itinerary_version_id FK
      string from_stop_id FK
      string to_stop_id FK
      float distance_m
      float duration_s
      json geometry
      string coordinate_system
    }
    ARRIVAL_EVENT {
      string id PK
      string exploration_session_id FK
      string itinerary_id FK
      string itinerary_version_id FK
      string place_id FK
      string source
      string status
    }
    USER_CONFIRMATION {
      string id PK
      string itinerary_id FK
      string version_id FK
      string action
      int expected_revision
    }
    USER_PLACE_SELECTION {
      string id PK
      string itinerary_id FK
      string place_id FK
      string actor_id
    }
```

Place provider identity 以 `(provider_name, provider_place_id)` 组合主键映射 canonical Place。Discovery 在一个探索会话中以 `(exploration_id, place_id)` 唯一。TrailPoint 对会话有稳定顺序和唯一约束。每份 ItineraryVersion 是完整 stop/route snapshot；stop 在版本内有唯一 place 和 sequence。RouteSegment 用组合外键确保起点终点属于同一版本。每个行程至多一个 active 和一个 candidate，数据库以 partial unique index 约束。用户确认记录保留接受、拒绝、撤销和 revision。

候选版本把规划结果和当前活动方案隔离。只有带期望 `state_revision` 的用户接受请求才切换 active。已完成、进行中、锁定、初始用户选择和后来明确加入的 stop 由 `ItineraryService` 验证并复制进新版本，避免提案丢失这些状态。

## 7. 前端状态与数据同步

- `frontend/src/main.tsx` 挂载 React。
- `App.tsx:Workspace` 提供页面路由和跨页状态。已初始化的 exploration/itinerary 快照保存在 localStorage 用于页面恢复，但 API refresh 从后端重读真实状态。
- `api/client.ts` 统一 base URL、HTTP 超时、JSON、统一 `ApiError` 和 REST 方法。Super Agent 请求等待上限为 200 秒，以覆盖后端最长 Loop 时限；普通请求使用 20 秒。
- `api/types.ts` 保存前后端共享的 TypeScript DTO 定义。
- `map/AmapView.tsx` 在常驻 `.map-canvas` ref 上加载 AMap JS SDK，设置 security code 后创建 Map instance，处理 overlay 更新、标记、路线和 trail discontinuity。`window.AMap` 存在不等于真实瓦片和图层请求都成功，浏览器验收应观察 map instance 与网络响应。
- `pages/ItineraryPage.tsx` 展示需求表单、已知地点手动选择、活动行程、候选差异和接受/拒绝。服务端 ItineraryVersion 是业务事实；候选确认前不覆盖 active。
- `pages/AgentsPage.tsx` 展示 API 返回的 Loop Trace、Agent invocation、Tool records、Critic findings 和 terminal state。没有 invocation 的 Agent 不补造执行卡片。
- `state/workflowSnapshot.ts` 仅保存最新脱敏展示数据。它不是服务端历史；`restored` 标记表示恢复显示，不会恢复 Loop 执行。
- `pages/MovementPage.tsx` 通过 Exploration API 刷新 session、trails 和 arrivals。点击清轨时仅在服务器 DELETE 成功后同步清除本地 map state。

Phase 8 实际浏览器检查确认 AMap SDK 和实例加载，地图 canvas 713×431，显示 3 个 marker 和 1 个 route layer，12 个 AMap/Autonavi 资源收到 HTTP 200。真实用户授权 GPS 本次没有在实体设备验证。

## 8. 从哪开始演示和定位

| 行为 | 代码入口 |
| --- | --- |
| 启动 API | `city_quest/main.py:create_app` |
| Provider/Agent 组装 | `city_quest/runtime.py:AgentRuntime` |
| Loop | `city_quest/agents/orchestrator.py:SuperAgentOrchestrator.run` |
| Tool 权限 | `city_quest/tools/registry.py:ToolRegistry.execute` |
| 初始 AI 规划 | `city_quest/agents/trip_planning.py:AITripPlanningWorkflow.run` |
| AI/手动修改 | `city_quest/agents/itinerary_modifications.py:ItineraryRevisionWorkflow` |
| 行程版本状态 | `city_quest/services/itineraries.py:ItineraryService` |
| Provider adapter | `city_quest/providers/places/amap.py`、`providers/routing/amap.py`、`providers/llm/openai_adapter.py` |
| 位置/轨迹/发现 | `city_quest/services/explorations.py`、`exploration_tracking.py`、`trails.py`、`discovery.py` |
| 到达 | `city_quest/services/arrivals.py:ArrivalService` |
| 地图和行程 UI | `frontend/src/map/AmapView.tsx`、`frontend/src/pages/ItineraryPage.tsx` |

