# CITY QUEST 当前架构

## 项目边界与运行原则

CITY QUEST 是独立的 Python/FastAPI 后端和 React + TypeScript 前端。运行时不导入旧 Decision Time Machine 包、不读取旧 `.env`、不依赖旧相对路径或复用旧数据库。旧仓库仅作为历史参考，旧项目和数据库不属于本项目运行依赖。

核心采用 Multi-Agent + 显式 Workflow 混合架构。Agent 负责意图理解、策略与内容组织。确定性服务负责地点有效性、坐标系统一、距离与移动、Geofence、状态版本、行程不变量、事件幂等和数据事务。LLM 不生成或计算坐标、距离、路线几何和到达判定。

下文记录当前代码实际存在的模块和调用边界。产品端已接入有限 Super Agent Loop，用于多日初始规划和行程修订。旅行费用预算已从当前规划、修改、Tool 和界面流程中移除。E1-E3 的行程地点候选与动态路线流程还使用确定性 Route Workflow 和 Critic。MCP Client/Server 使用官方 SDK，但 FastAPI composition 默认不启用 MCP。景点知识检索、Guide Agent、SSE、Outbox、后台 Worker 和用户认证尚未实现。

## 当前主要目录

```text
city-quest/
  city_quest/
    main.py                           # FastAPI application factory/composition root
    api/                               # health, places, itineraries, coordinates, explorations
    core/                              # config, logging, errors, request IDs
    domain/                            # Pydantic contracts and deterministic domain rules
    repositories/                      # SQLAlchemy data access
    services/                          # itinerary, discovery, place, movement, arrival
    agents/                            # Super Agent Loop and product workflow coordinators
    tools/                             # shared typed, permission-checked Tool Registry
    mcp/                               # official SDK stdio Client and standalone Server
    providers/
      places/ routing/ knowledge/ llm/
    skills/                            # versioned Markdown Skills Loader and files
    db/                                # session, ORM models and metadata
  alembic/versions/                    # nine historical schema migrations
  tests/
    unit/ integration/ contract/
  docs/                                # architecture, migration, phase reports and audits
  data/                                # new CITY QUEST database, gitignored
  .env.example
  .gitignore
  pyproject.toml                       # one authoritative dependency/config entry
  alembic.ini
  README.md
```

`city_quest` is the installable backend package. `pyproject.toml` and `uv.lock` define Python dependencies. `data/city_quest.sqlite3` is the project-local database path and is ignored by Git. `archive/` contains historical material and is not loaded by the application.

## Component graph

```mermaid
flowchart TD
    Browser[React + TypeScript client] --> API[FastAPI REST API]
    API --> Services[Domain Services]
    API --> Workflow[Product Workflows]
    Workflow --> Loop[Bounded Super Agent Loop]
    Loop --> Agents[Discovery / Route / Critic capabilities]
    Loop --> Registry[Shared Tool Registry]
    Agents --> Skills[Markdown Skills]
    Registry --> Services
    Registry -. optional, disabled by default .-> MCPClient[Official MCP Client]
    MCPClient <-->|stdio MCP protocol| MCPServer[Standalone MCP Server]
    Services --> Providers[Places / Routing / LLM Adapters]
    Workflow --> Providers
    Services --> Repositories[Repositories]
    Repositories --> DB[(SQLite via SQLAlchemy + Alembic)]
```

## Workflow and data ownership

1. FastAPI validates request schemas and attaches request identifiers. Authentication and multi-user authorization are not implemented.
2. AI planning and conversational revision requests enter the shared finite `SuperAgentOrchestrator`. Each iteration requests a new structured decision, executes an authorized Tool or child Agent, reviews evidence, and makes findings available to the next decision until a terminal condition or configured limit.
3. Route proposal APIs and arrival-triggered route updates use the product Route workflow. They call deterministic planning and Critic logic and still create a candidate that requires explicit user confirmation.
4. Tool Registry validates input/output schemas, permissions, timeout and records execution provenance. Agent code does not access SQLAlchemy sessions directly.
5. Services own domain transitions and transaction boundaries. Repositories encapsulate persistence. Alembic owns schema evolution.
6. Provider adapters normalize external APIs and report typed failures. Explicit test providers carry Mock provenance. Missing runtime credentials do not prevent startup and actual calls fail clearly.

## Domain workflow outline

### Discovery

Position ingestion validates coordinate system, freshness, accuracy and revision. A deterministic threshold/cooldown policy decides when to search. Discovery Service calls the Places Provider, normalizes and deduplicates results, and persists source and discovery status. A separate DiscoveryWorkflow can invoke Discovery Agent and the shared Tool Registry. Discovering never automatically adds a stop to the user's itinerary.

### Itinerary planning and replanning

Route Agent may propose a visit order using real Routing Provider routes and the user's constraints. Completed and locked stops are invariant. New and reordered itineraries are saved as versioned proposals. Critic performs explicit checks for omitted/duplicate/locked/completed stops and constraints. Only explicit acceptance under the expected version atomically advances the current itinerary. Undo points to a prior exact version. When routes are unavailable, distance, geometry and ETA remain unavailable/null.

### Movement and arrival

Normal mode stores client-reported positions; the server cannot verify hardware GPS provenance. Teacher Demo uses an explicitly Mock source. Both use shared exploration and tracking services. Trail points carry source, coordinate system, order and discontinuity. Arrival uses deterministic geodesic distance and persists idempotent events while updating only the current eligible stop. Arrival does not call Guide or generate place narration.

### Guide and knowledge

Knowledge Provider Protocol exists, but no Knowledge Retrieval API, knowledge service or Guide Agent product flow is implemented. Place details are read from persisted Place records. Missing facts and photos remain unavailable rather than inferred.

## Storage model and safety

Persisted entities include Place and provider mappings, Discovery records, ExplorationSession, TrailPoint, Trip/Itinerary/ItineraryVersion/Stop/RouteSegment, and ArrivalEvent. The legacy nullable `budget_summary` column remains mapped for database compatibility and its contents are hidden from current API snapshots. Coordinate-bearing data retains coordinate system and source. Agent/Tool/MCP and Super Agent loop traces are request-time records; the client may store a sanitized latest workflow display snapshot in localStorage. Server-side workflow history, Conversation, KnowledgeSource, GeofenceState and Outbox tables are not implemented.

The new database is `data/city_quest.sqlite3`, created by SQLAlchemy 2 and Alembic migrations. The DTM SQLite database is not imported. Its original remains at the old project's data path and a verified backup is stored under `archive/legacy-decision-time-machine/`. Neither old file is modified by this new project.

No API key is stored in a database, logged, or committed. `.env.example` contains variable names and safe empty/demo values only. Actual `.env` is local and ignored. Provider response payloads are treated as untrusted input, particularly web content. Precise position and conversation data are excluded from general logs unless operationally required and protected.

## Transport and errors

REST API prefix is `/api/v1`; OpenAPI is generated from FastAPI/Pydantic contracts. Error responses include request ID and stable error code. Validation, missing-resource, version-conflict and Provider errors are translated centrally. Current workflows run synchronously with finite iteration and timeout limits; there is no job queue or SSE progress API.

## Provider decisions

AMap Web Service adapters provide POI search and walking routes behind separate Places and Routing protocols. The browser map uses the AMap JavaScript SDK and its separate browser key. An OpenAI-compatible structured-output adapter is selected through Settings. Knowledge has only an unconfigured Protocol. Provider credentials remain optional at startup and actual verification status is recorded in `REAL_PROVIDER_ACCEPTANCE_REPORT.md`.

## Migration boundary

Only reviewed infrastructure patterns are candidates for adaptation: LLM Protocol/structured output, real MCP SDK transport/session behavior, Agent base execution metadata, Markdown file loading, Pydantic env validation, pytest patterns, and isolated Python tools. The old SuperAgent's concurrent scheduling approach may inform, but its startup-analysis/peer-refinement workflow is replaced with intent-based City Quest routing. Old modules are not imported directly into `city_quest` at runtime. Detailed source-to-target mapping and compatibility notes are in `MIGRATION_DESIGN.md`.

## Phase C Agent Runtime foundation

The generic Runtime uses a structured `SuperAgentDecision` for one next action. `SuperAgentOrchestrator.run()` maintains an in-memory `AgentLoopState`, requests a fresh decision each iteration, executes one authorized Tool Registry call or authorized child Agent, and reviews the resulting evidence with `WorkflowCriticAgent`. Findings and bounded recent results enter the next decision context. The Loop has configurable iteration and duration limits, cancellation, repeat-action protection, explicit terminal reasons, and an execution trace. It does not persist workflow history.

Product wiring: `POST /api/v1/itineraries/{itinerary_id}/places/{place_id}/proposal` runs the shared Loop with `route_agent` as the required child. Route Agent uses the existing registered walking-route Tool and deterministic `RoutePlanningService`; coordinates, route geometry, distance, and duration continue to come from the configured Routing Provider. E1 proposal validation and deterministic `RouteCritic` run before creating the candidate. `WorkflowCriticAgent` reviews Loop evidence, and E1 still requires user confirmation before switching the active itinerary. A missing LLM Provider produces a failed Loop result without a candidate.

The Tool Registry owns local function and MCP execution. A tool definition includes input/output schema, explicit permission, timeout, origin and mock marker. Local tools remain Python functions. MCP tools are discovered over the official SDK's stdio session and separately named `mcp.<server>.<tool>`. Their discovered input and output JSON Schemas are validated in addition to Registry Pydantic validation. The MCP bridge only registers remote calls and never turns a local function into an MCP call.

The Skills Loader parses YAML frontmatter and Markdown content without executing it. Metadata requires a matching safe filename/name, semantic version and description, and can restrict enablement and Agent scope. The current generic skills provide safety/source constraints, not city-specific business behavior.

`OpenAIProvider` uses the official async SDK structured parser. It has a total timeout, zero SDK-internal retries, and an explicit bounded retry loop for timeout, connection/server unavailability and rate limits. Authentication, invalid request, invalid structured response, timeout, rate limit and provider outage map to typed codes. Call records contain duration, attempts, usage counts and provider request ID without prompts or secrets. When the provider or key is absent, a call raises `provider_not_configured`; deterministic outputs used in tests declare `is_mock=true` and `status=mock`.

Phase C does not include POI, routing, discovery, itinerary, movement, arrival or knowledge business tools. The MCP example reports provider readiness only. These contracts are foundations for later domain phases and do not claim map capability.

## Phase D1 Place and coordinate foundation

`Place` stores canonical WGS84 coordinates as nullable values with an explicit `coordinate_system`; input coordinate system and the pinned conversion library/version are stored as provenance. `place_provider_identities` maps multiple external provider IDs to one internal Place with a composite uniqueness constraint. The Place Service deduplicates by provider identity, same-city normalized name/address, or similar name within a measured WGS84 Geodesic radius. A same name by itself never merges places across cities or distant locations.

Coordinate conversions use the pinned `coordtransform==0.2.1` library. Tests compare its output at the known Beijing WGS84/GCJ02/BD09 control point and check every round-trip at a Changsha-domain point stays under two meters. This is a tested library error boundary for that point and version, not a universal surveyed-position guarantee. No verified Changsha place rows are seeded.

## Phase D2 Places Provider

`PlacesProvider` is the business-facing Protocol for keyword search, nearby search, and provider-ID detail lookup. `AmapPlacesProvider` is an adapter for the documented AMap Web Service endpoints `/v3/place/text`, `/v3/place/around`, and `/v3/place/detail`. It sends AMap's GCJ-02 `location` value after deterministic conversion, bounds `offset` at 25, validates request and response fields, and normalizes POIs into provider-neutral contracts. Each HTTP attempt has a timeout, an explicit bounded retry policy, local per-minute and per-day budgets, concurrency control, and a sanitized call record. AMap `infocode` values are mapped to stable application errors. A missing key never prevents startup and returns `provider_not_configured` when a call is attempted.

No online AMap request was made during this phase because `CITYQUEST_AMAP_WEB_SERVICE_KEY` is not configured. HTTPX `MockTransport` tests exercise the same adapter, endpoint paths, parameter encoding, response parser, retry path, quota path, and error mapping. Test POIs are marked as Mock and are not Changsha verification data.

## Phase D3 Dynamic discovery

`DiscoveryService` owns all deterministic policy. It converts the incoming position to WGS84, measures WGS84 geodesic movement, applies the 150-meter trigger and 30-second cooldown, chooses configured default categories when a caller omits them, calls the Places Provider, persists a discovery batch and session cursor, upserts canonical Places, and suppresses duplicate discoveries within one exploration. The default radius is 800 meters and the result limit is 20. A discovery row starts as `discovered`; `selected` and `saved` are explicit status updates and have no itinerary write side effect.

`discover_nearby_places` is a real Tool Registry entry with Pydantic input/output schemas and the `places:discover` permission. `DiscoveryWorkflow` invokes that tool through the registry, then passes only its returned candidates to `DiscoveryAgent`. The Agent may explain and filter candidates, but unknown IDs are removed and it cannot perform spatial calculations or persistence. The service, Tool Registry record, and Agent execution each preserve request/correlation IDs and Mock provenance. An unconfigured provider still returns `provider_not_configured`, and no candidate is fabricated.

Production wiring boundary: the current F2 `ExplorationTrackingService` calls `DiscoveryService.discover()` directly after position/trail persistence. `AgentRuntime.build_discovery_workflow()` constructs the Agent workflow for explicit callers/tests, but the current position API does not invoke it. Thus nearby discovery is live and deterministic, while Discovery Agent analysis is not part of the user movement request.

## Phase E1 Trip and itinerary domain

`Trip` owns the user and city lifecycle. One `Itinerary` aggregate stores the current immutable version number and a monotonic `state_revision`. Each `ItineraryVersion` is an ordered snapshot with travel mode, optional time budget and start point, creation reason, and status. Every version has its own `ItineraryStop` rows and optional provider-backed `RouteSegment` rows. Stops record explicit user-selection provenance, lock state, planned/in-progress/completed/skipped/removed state, completion time, and nullable route/visit estimates. Route geometry is nullable and, when present, must carry its coordinate system. Distances and durations are nullable until supplied by a Routing Provider.

Initial stops are accepted only from an explicit user-selected Place ID list. A Discovery that is still `discovered` cannot be used as an itinerary stop. Discovery-origin stop proposals require both a persisted user selection for that itinerary and a matching `PlaceDiscovery` with `selected` status. New user choices are recorded in `itinerary_user_place_selections`. This selection record is separate from the planning Agent's proposal, so the Agent cannot manufacture user consent.

Every replan is stored as a `candidate` version while the current pointer and active version remain unchanged. The candidate is accepted only by an explicit user confirmation with the current `state_revision`. Rejection records the user's decision and leaves the current version unchanged. Undo creates a new active version copied from the exact prior accepted snapshot, with a confirmation audit record. Undo is rejected when it would erase a completed or locked stop. A failed validation or stale revision rolls back without changing the current snapshot.

```mermaid
stateDiagram-v2
    [*] --> active: initial user-selected version
    active --> candidate: proposal created, current pointer unchanged
    candidate --> active: user accepts, candidate becomes current
    candidate --> rejected: user rejects, current version unchanged
    active --> superseded: explicit state change or accepted replacement
    superseded --> active: exact prior content copied as a new undo version
```

SQLite constraints enforce one active version and at most one pending candidate per itinerary, one in-progress stop per version, unique stop sequence and Place per version, valid lifecycle values, and RouteSegment endpoints from the same itinerary version. The Service additionally enforces protected stop ordering and optimistic concurrency. E1 does not invoke a map Provider or generate route estimates.

## Phase E2 Walking Routing Provider

`RoutingProvider` remains a narrow Protocol for one origin-to-destination route. The configured AMap adapter supports walking only and uses `GET /v3/direction/walking`. It normalizes request coordinates to GCJ-02 through the existing `CoordinateTransformer`, requests `extensions=all` and JSON, and parses the first provider path with its ordered steps. A route with missing geometry keeps its provider distance/time and ordered steps while setting route geometry to unavailable and leaving E1 geometry fields null. The adapter never builds a path from the endpoints.

AMap timeout, retry bound, per-minute/day request budget, concurrency limit, SecretStr key, call record and safe Provider errors reuse the Phase D AMap infrastructure. The route adapter logs only operation, IDs, attempt, elapsed time, HTTP status and stable error code. Its `RouteResponse.to_route_segment_values` maps a measured one-leg route to E1 RouteSegment fields but does not persist or mutate an itinerary. No itinerary Service, proposal, acceptance, rejection or undo flow is invoked by the Provider.

## Phase E3 Dynamic itinerary replanning

`AgentRuntime.build_itinerary_workflow(session)` binds the configured Routing Provider, shared Tool Registry and Skills Loader to `ItinerarySuperAgent`. The Super Agent coordinates a deterministic `RouteAgent`, a Tool Registry walking-route call, a deterministic `RouteCritic`, and the existing transactional E1 `ItineraryService`. The Route Agent loads the versioned `route_agent` Skill and uses only the registered walking route tool. It does not ask an LLM to invent or optimize route facts. A new Place is inserted after the last position-protected stop, preserving the existing relative order and limiting each replan to one full candidate route measurement.

Initial planning accepts explicit Place IDs, validates active coordinates and Discovery state, obtains a measured route for each adjacent pair, and creates version 1 with its route segments. Dynamic addition records the explicit user selection first, plans the deterministic insertion, and calls `ItineraryService.validate_proposal` before Critic review. E1 validates expected revision, active Places, selection records, completed/in-progress/locked positions and user-selected stop retention without writing. Critic checks adjacent route coverage, Provider identity, nonnegative metrics and geometry coordinate consistency. Only a plan passing both checks is persisted as a candidate. A Provider or validation failure leaves the active itinerary version unchanged.

Accepted candidate data switches through the E1 acceptance transaction. Rejection retains the prior active version. Undo copies a prior snapshot and its route segments into a new version. Candidate and active snapshots expose ordered stops, lifecycle/lock state and measured route legs. Each route leg keeps its Provider name and `is_mock` provenance. Phase E3 uses the E2 V3 Provider contract; it does not migrate to V5 or add an itinerary HTTP API.

## Phase F1 Position access and demo movement

`ExplorationSession` is the shared position-state aggregate for both normal and teacher-demo modes. It stores only the latest `PositionFix`, the declared coordinate system and provenance, session mode/status, optional demo reset point, configured meter step and an optimistic `state_revision`. F1 does not persist a stream of positions. Device fixes retain the input point unchanged. WGS84/GCJ-02/BD-09 conversion reuses the Phase D `CoordinateTransformer` at consumers that need another coordinate system.

Normal sessions start in `awaiting_location`. An authenticated client integration is not yet part of this phase, so the position endpoint accepts a client-reported point and accuracy, validates timestamp freshness and server-received revision, and records it as `device_gps` with `is_mock=false`. This is client-provided location metadata and does not attest browser/device permission or sensor authenticity. Device permission denial stays a client responsibility and should be represented by the client without sending a fabricated fix.

Teacher-demo sessions require an explicit starting point and use `demo_start`, `demo_keyboard`, `demo_reset` or `demo_teleport` provenance with `is_mock=true` and no claimed GPS accuracy. Directional movement uses GeographicLib geodesic calculations in meters after converting to WGS84, then converts the result back to the demo session coordinate system. Pausing blocks keyboard movement. Reset restores the explicit demo start point. Mode changes are allowed only before the first normal fix or from a paused demo, and switching back to normal clears demo coordinates and waits for a new device fix.

All mutable session endpoints require `expected_revision` and use Repository compare-and-set updates. REST routes are under `/api/v1/explorations`. Manual demo arrival trigger uses the F3 Arrival Service and labels the source `demo_manual`; GPS geofence, event persistence and visit completion follow the F3 rules below.

## Phase F2 Trail and movement-triggered discovery

`TrailPoint` persists one accepted position event with session-scoped sequence, original coordinate system, position source, mock provenance, accuracy when supplied, captured/received timestamps and `is_discontinuity`. The F1 session revision compare-and-set and TrailPoint insert share a transaction. Duplicate sub-5-centimeter fixes update the current session snapshot but do not add repeated trail points. Pause/resume create no points. The initial demo point is sequence 1.

Normal fixes and demo keyboard moves pass through the same `TrailService`. Teleport/reset always append a discontinuity point and return a `discontinuity_position` discovery summary. A normal WGS84 displacement above 5 km between fixes is retained as a discontinuity instead of being connected as a plausible movement segment. F2 does not calculate connector geometry. Trail clients receive the break marker so they can start a new line.

After the session and point transaction commits, `ExplorationTrackingService` calls the existing D3 `DiscoveryService` with the original point, source and session city. D3 remains the sole owner of the 800-meter radius, 150-meter displacement threshold, 30-second cooldown, 20-result cap, normalization, deduplication and `discovered` persistence. Candidate results are returned with provider/mock provenance. Discovery never changes a candidate to selected/saved and never writes an itinerary or calls Route Agent.

Provider discovery happens after the position/trail commit. A missing key or Provider failure returns an error summary while leaving the new position and TrailPoint available. `DiscoverySessionState.last_attempted_at` is atomically reserved before an outbound call, so concurrent or repeated updates cannot hammer a failing Provider inside the existing cooldown window. A failed attempt does not move D3's last successful search center/time, so a later eligible update can retry. Trail reads use `GET /api/v1/explorations/{session_id}/trail?after_sequence=<n>&limit=<1..500>` and return stable order and discontinuity metadata.

## Phase F3 Geofence arrivals and progress

An Exploration Session can optionally reference an owner/city-matched active Itinerary. Sessions without an explicit link can still record location and discovery, but F3 does not guess which trip should receive progress events. `GeofenceService` converts input and canonical Place coordinates through the shared Phase D transformer to WGS84 and uses the existing GeographicLib geodesic distance function. The Place's configured `geofence_radius_m` is the fence. A device fix must be fresh, continuous, and sufficiently accurate that `distance + accuracy <= radius`. Discontinuities and ordinary Discovery candidates are never treated as arrivals.

Only the active itinerary's in-progress stop is targeted. If none exists, the first planned stop is the target. A point inside another itinerary Place cannot complete it out of order. Teacher Demo manual arrival uses source `demo_manual` and the same target/transaction logic, while explicitly bypassing GPS/geofence claims.

`ArrivalEvent` is unique per `(exploration_session_id, place_id)` and records source, measurement, event time and the completed ItineraryVersion. E1 stop completion, version transition and event insertion commit in one SQLAlchemy transaction. Repeated events return the existing event as a duplicate. Any event or progress write failure rolls the whole transaction back.

After the completion transaction commits, the existing Itinerary Super Agent, Route Agent, deterministic Route Critic and E2 Routing Provider prepare a route candidate for the remaining stop sequence. Completed-prefix RouteSegments are retained; legs from the completed arrival anchor onward are measured again through the registered walking-route Tool. The route candidate uses `route_updated` and remains subject to E1 acceptance. Provider or Critic failure leaves the just-completed active version and its previous routes intact. Completing the last stop creates no empty route proposal. No arrival path calls Guide/LLM narration. Place details are returned only by an explicit read API.

F3 REST data is exposed through the location response's `arrival_summary`, `GET /api/v1/explorations/{id}/arrivals`, `GET /api/v1/itineraries/{id}`, itinerary history/accept/reject endpoints, and `GET /api/v1/places/{id}`. Normal position arrivals retain the client-reported GPS provenance boundary. Manual events are explicitly labeled `demo_manual`.

## Phase G Web client

The separate `frontend/` application uses React, TypeScript, Vite, React Router, and Lucide icons. Its route pages are Home, Explore, Agent workflow, Place details, Itinerary, Route, Movement and arrivals, Guide, and Collection. Shared navigation, page headings, cards, status badges, and the typed API client live under `frontend/src/components` and `frontend/src/api`.

The web client calls the existing REST services for exploration sessions, device fixes, demo movement, trails, arrivals, itinerary versions, place details, and confirmation. Phase G adds narrow REST adapters for keyword POI search, session discovery list/saved state, initial itinerary creation, explicit place proposal, and batch coordinate conversion. The itinerary UI invokes the E3 place proposal endpoint, which runs the Phase 2 Super Agent Loop. Its response includes the current loop trace, Agent and Tool invocation records, Critic findings, candidate, and terminal reason. There is no persisted task-history API, so the Agent page only shows the latest actual workflow response held by the current browser session.

`POST /api/v1/coordinates/convert` delegates conversion to the Phase D `CoordinateTransformer`. The map adapter converts all WGS84/BD-09 points to GCJ-02 before rendering AMap. Provider route geometry is drawn only when the returned geometry contains at least two points. Trail segments split at backend-marked discontinuities. If `VITE_AMAP_JS_KEY` is absent, the map view reports the missing browser map configuration and does not render a static map image.

The server-side AMap Web Service key stays in `CITYQUEST_AMAP_WEB_SERVICE_KEY`. The browser requires a separate AMap JavaScript key in `VITE_AMAP_JS_KEY`, restricted by AMap's browser domain policy. An optional `VITE_AMAP_SECURITY_CODE` is used only by the browser SDK. Normal location fixes originate from browser Geolocation and remain labeled as client-reported data. Teacher Demo movement calls F1/F2/F3 REST endpoints and retains `is_mock` provenance. Phase 6 adds a session-scoped server TrailPoint deletion endpoint, and the client clears its map only after a successful response.

The Guide page does not submit questions because no Guide or knowledge retrieval REST endpoint exists. Place details show only persisted POI facts. Ratings, photos, weather, cultural descriptions, and operating information are omitted when the backend has no sourced values. Favorites use the existing session discovery state, and discovered POIs do not enter an itinerary without an explicit user action.

The Agent page displays Loop events in iteration order and uses the returned Agent invocations, Tool records, findings, terminal state, and reason. Events that did not occur are omitted. Routing and LLM Mock provenance remains explicit in returned records.

## Phase 3 AI initial trip planning

`POST /api/v1/itineraries/ai-plan` accepts a validated destination, date range, travelers, interests, pace, transport preference, must-visit places, exclusions, and special requirements. It has no travel expense budget inputs. The shared `SuperAgentOrchestrator` chooses search topics and schedules the existing `DiscoveryAgent` and `RouteAgent`. Discovery calls the bounded `search_travel_places` Tool through the shared Registry. The Tool uses the configured Places Provider, then `PlaceSearchService.persist_results()` stores canonical Place records with Provider identity, coordinate conversion, source, and Mock provenance. `DiscoveryAgent` can return only IDs present in those Tool results.

The Super Agent then chooses a multi-day `RouteAgent` plan using the searched and Discovery-approved Place IDs. Deterministic validation enforces requested dates, distinct Provider Place IDs, required visits, excluded type matches, pace caps, and chronological schedules. The Route Agent requests only same-day walking legs through the existing registered walking Tool. Each date has a plan with a theme, ordered stops, suggested arrival/visit times, route support status, measured day totals when walking routes are available, and explanatory notes. No lodging start point is invented. Public transport, driving, and mixed transport remain explicit unsupported route modes with no fabricated segment metrics. Unknown prices and opening hours remain unknown.

An initial planning Discovery action accepts up to two topic IDs because each Places search is capped at ten results and the Discovery Agent validates at most twenty candidates. Must-visit topics are searched first. Super Agent still makes a fresh model decision for every Loop iteration. Successful Discovery and Route evidence is accumulated for the final WorkflowCritic review instead of making an intermediate Critic request after each successful action. Failed actions and incomplete finish proposals retain their review paths. Critic findings from a rejected final review return to the next Super Agent decision. A candidate is persisted only after the Loop and deterministic itinerary checks succeed.

`ItineraryVersion.planning_request` and `daily_plan` persist planning inputs and dated output as JSON. Initial AI planning creates an empty active baseline version and a full `candidate` version. This keeps E1's existing single-candidate, optimistic revision, acceptance, rejection, and confirmation flow. AI-selected stops use `selection_source=agent`; Discovery-origin selections continue to require the existing explicit selection record. Accepting the candidate switches the current version. Rejecting it leaves the active empty baseline in place. No plan is auto-accepted.

The Agent page receives the real in-request Loop trace. The itinerary page displays all candidate days, links each POI to its existing details page, supports selecting a day for map display, shows provider route facts, and uses an explicit no-photo placeholder because the Places Provider does not expose a verified image source. Travel expense budgets are no longer collected, calculated, reviewed, or displayed. Search and Loop execution run synchronously in one request with existing bounded search, iteration, and timeout limits. Workflow history is not stored server-side.

Vite development origins `http://localhost:5173` and `http://127.0.0.1:5173` are allowed by the FastAPI CORS middleware. Frontend runtime configuration is in `frontend/.env.example`; it contains no service secrets.

## Travel expense budget removal

Travel expense budget inputs, calculations, Tool registration, Agent decisions and Critic rules, API reassessment, response summaries, and itinerary UI have been removed. The finite Super Agent Loop still requests a fresh decision on each iteration and retains Discovery Agent, Route Agent, WorkflowCriticAgent, execution evidence feedback, termination decisions, and the hard limit of eight iterations. Provider call quotas and retry limits remain because they control external request reliability rather than a travel plan's expenses.

The historical `itinerary_versions.budget_summary` column remains in the database and is mapped as `legacy_budget_summary` so existing databases and historical rows remain readable. Current API snapshots omit that field. Old `planning_request` JSON is filtered to remove legacy expense keys when exposed or used to rebuild a planning request. No migration is required for removal.

## Phase 5 Conversational and manual itinerary revisions

`POST /api/v1/itineraries/{id}/revisions/ai` accepts an instruction, `expected_revision`, and explicit `base_version_number`. The shared `SuperAgentOrchestrator` requires a structured `ItineraryRevisionIntent` on its first decision. Clarification requests return without a candidate. Otherwise the Super Agent can dispatch the existing Discovery Agent and Route Agent. Discovery searches through the existing Places Provider Tool and returns only eligible, coordinate-bearing provider Place IDs. Route Agent measures same-day adjacent legs through the existing Routing Tool. No LLM supplies route metrics.

The Route Agent proposal is checked against both the active itinerary invariants and the explicit source version. Completed, in-progress, and locked stops remain protected. Original or later explicitly selected Places can be removed only when their IDs are recorded as a user-requested removal in the revision intent and route action. New stops must have persisted Place records and selection records. `WorkflowCriticAgent` findings return to the next Super Agent decision, while `RouteCritic` and `ItineraryService` enforce deterministic route and state invariants before writing.

`POST /api/v1/itineraries/{id}/revisions/manual` accepts a full ordered dated plan. It rejects duplicate Places, invalid dates, unavailable Places, unsupported pace counts, provider route failures, and protected-stop changes. New Places can be selected only from the existing city Place catalog. Both paths use `RouteAgent.plan_multiday`, the registered route Tool, and the same `ItineraryService.propose` operation.

When there is no pending candidate, a revision creates a new candidate based on the active version and leaves the active pointer unchanged. When a candidate already exists, the caller must specify its version as the base. The previous candidate is recorded as rejected/superseded by a user-confirmation record and the new proposal is stored as a fresh candidate based on the active version. The optimistic `state_revision` is checked before work and again in the version transaction. Accept and reject continue to use the existing E1 endpoints. This phase adds no tables or migration. Existing `created_by`, `change_reason`, `planning_request`, `daily_plan`, route, candidate, and confirmation fields carry the revision metadata.

The itinerary page shows the selected edit base, real Loop events and Critic findings, and backend-computed additions/removals/moves/day changes. Manual controls edit a local dated draft with existing Places, explicit up/down ordering, day assignment, arrival time, visit duration, and removals. Protected stops have disabled manual controls. Submitting either editor returns a candidate and does not change the active itinerary. The API does not persist chat transcripts or workflow history.

## Phase 6 trail clearing, workflow display snapshot, and photo-source boundary

`DELETE /api/v1/explorations/{session_id}/trail` first validates the ExplorationSession, deletes only `TrailPoint` rows filtered by that session ID, and commits the delete in one SQLAlchemy transaction. Any database failure rolls back and returns an error. ExplorationSession, discoveries, ArrivalEvents, Place records, Trips and ItineraryVersions are separate rows and are not part of the delete. No schema migration is required.

The React client saves one sanitized, versioned latest-workflow display snapshot under a dedicated localStorage key after a workflow response. The snapshot retains bounded Loop events and execution summaries, Agent invocation metadata, Tool names/status/provenance, Critic findings, a short request summary, candidate reference and save time. It omits raw Tool results and provider payloads. On page load, the Agent page can show this as a restored historical display and labels it accordingly. Restoring performs no model or Tool request. When an itinerary reference exists, the client fetches the current snapshot and history from the server and refreshes the displayed candidate status. Clearing the snapshot affects browser storage only. Invalid snapshot JSON/version is removed safely.

The existing AMap Web Service POI response documents a `photos` field only for hotel-related POIs and marks that field as gradually deprecated. It does not provide photo author/license metadata needed by this client. The Places contract has no attraction photo field or other configured image Provider. CITY QUEST therefore continues to use the existing clearly labeled Place and itinerary placeholders. It does not display unrelated or generated images as real attraction photos.

## Phase 8 final acceptance and client timeout alignment

The normal bounded Loop supports up to eight iterations and a configured total execution duration up to 180 seconds. The browser API client uses a 200-second request timeout for AI initial planning and AI itinerary revision so the client does not abandon an otherwise valid bounded server request after the former generic 20-second UI timeout. The server Loop deadline remains authoritative.

Phase 8 browser acceptance also confirmed that manual-revision request DTOs send only fields allowed by `ManualItineraryRevisionRequest`; `schedule_is_suggestion` remains a UI/daily-plan annotation and is not part of that request schema. Neither correction changes database semantics or candidate confirmation rules.

Phase 8 validated the current local database backup, migration 0009 on an isolated copy, then upgraded the original database from 0008 to 0009 without rebuilding it. Real AMap POI and walking-route calls and one minimal OpenAI-compatible structured call succeeded. A complete real AI trip-planning request ended in Provider timeout before the first Loop action, so no real AI plan was created. Phase 8 provider and browser results are separated from Mock automated tests in `docs/FINAL_ACCEPTANCE_REPORT.md`.
