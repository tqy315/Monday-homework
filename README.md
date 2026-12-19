# CITY QUEST

CITY QUEST is a FastAPI backend and a separate React + TypeScript web client. The project is independent from the sibling Decision Time Machine project. It does not import its Python modules, read its `.env`, or use its database.

## Requirements

- Python 3.11 or later
- `uv` for reproducible environment and lockfile management

## Install

From this directory, create and sync the project environment:

```powershell
uv sync --python 3.11
Copy-Item .env.example .env
```

The example config leaves all external providers disabled. No map or LLM API key is required to start the service or run tests. Real Agent execution calls the selected LLM Adapter. With `CITYQUEST_LLM_PROVIDER=none`, attempting a model call returns `provider_not_configured`; the runtime never invents an answer. Unit/integration tests inject an explicitly marked local test provider.

## Initialize the database

```powershell
uv run alembic upgrade head
```

The default database is `data/city_quest.sqlite3`, anchored to this project even when commands run from another working directory. The initial migration creates the infrastructure `system_metadata` table. No old Decision Time Machine data is imported.

## Run the API

```powershell
uv run uvicorn city_quest.main:app --host 127.0.0.1 --port 8000
```

- `GET /health/live` checks process liveness.
- `GET /health` and `GET /health/ready` check SQLite readiness.
- `GET /openapi.json` exposes the generated API contract.

On Windows, after configuring root `.env` and `frontend/.env`, run `./start-city-quest.ps1`. It applies pending Alembic migrations, installs frontend dependencies from the lockfile when `frontend/node_modules` is absent, opens backend and frontend terminals, waits for both services, and opens the browser. To start without opening a browser, run `./start-city-quest.ps1 -SkipBrowser`.

## Run the web client

From the project directory, install the frontend lockfile and start Vite:

```powershell
cd frontend
npm ci
npm run dev
```

The client is served at `http://127.0.0.1:5173/` and calls the backend at `http://127.0.0.1:8000` by default. Copy `frontend/.env.example` to `frontend/.env` to configure a different API address or the browser-only AMap JavaScript API key and security code. The browser key is separate from the server-side AMap Web Service key.

Readiness returns HTTP 503 with a request ID if the database is unavailable or has not been migrated. Liveness remains available during a database outage.

## Run tests

```powershell
uv run pytest -q
```

Tests create temporary SQLite databases and never open the legacy database or its archive.

## Agent and MCP implementation status

The shared `SuperAgentOrchestrator` requests one structured decision on each bounded iteration, executes one authorized Tool or child Agent, and sends execution evidence to `WorkflowCriticAgent`. Critic findings and the latest results are included in the next decision context. Place proposal requests use this Loop to dispatch the existing Route Agent. Deterministic Route Critic and E1 checks still guard candidate creation, and the candidate waits for explicit confirmation.

Skills load from versioned Markdown frontmatter for generic LLM Agent calls. Local Python tools and discovered MCP tools retain separate `origin` values and go through the same Registry permission boundary. The MCP client uses the official SDK, but the application constructs `AgentRuntime` with MCP disabled by default. The standalone server currently exposes only provider readiness and does not search POIs or calculate routes.

Enable OpenAI calls with `CITYQUEST_LLM_PROVIDER=openai`, `CITYQUEST_OPENAI_API_KEY`, and optionally `CITYQUEST_OPENAI_MODEL` and `CITYQUEST_OPENAI_BASE_URL`. Provider timeout and bounded retry controls are `CITYQUEST_LLM_TIMEOUT_SECONDS`, `CITYQUEST_LLM_MAX_RETRIES`, and `CITYQUEST_LLM_RETRY_BACKOFF_SECONDS`.

The local MCP server can be started independently:

```powershell
uv run python -m city_quest.mcp.server
```

It uses stdio and currently provides `get_provider_readiness`. This tool reports configuration state only. It does not search POIs or calculate routes. An application can explicitly enable `MCPToolBridge`, discover its schemas, and register the remote tool under an MCP-specific permission.

## Provider configuration

Provider interfaces validate request/response contracts. AMap POI and walking-route adapters and the OpenAI-compatible adapter are implemented. Their local credentials and online verification status vary by environment; see `docs/REAL_PROVIDER_ACCEPTANCE_REPORT.md` for the latest recorded real-service checks. Knowledge retrieval is not implemented. Missing provider configuration returns a typed error instead of fabricated output. See `docs/PROVIDER_CONFIGURATION.md`.

## Project guides

- `docs/ARCHITECTURE.md` describes the current implemented architecture and its product boundaries.
- `docs/PHASE_2_REPORT.md` through `docs/PHASE_7_REPORT.md` record phase work and validation. Earlier migration phases have their existing phase-specific reports. Older reports are historical snapshots.
- `docs/FINAL_ACCEPTANCE_REPORT.md` records Phase 8 automated, Provider, browser, and database acceptance with REAL/MOCK distinctions.
- `docs/CODE_WALKTHROUGH.md` follows the real runtime, API, Agent, Provider, persistence, and frontend call paths.
- `docs/DEFENSE_GUIDE.md` contains architecture diagrams, technical questions, limitations, and an 8–12 minute demo script.
- `docs/CODE_SIZE_ANALYSIS.md` records the project size and complexity measurement method.

AI planning and revision HTTP calls can run for the configured Super Agent Loop duration, so the browser API client allows up to 200 seconds for those calls. The backend still enforces its configured Loop deadline and returns a terminal timeout result when exceeded.

## Current product boundaries

The current backend supports place search/discovery, versioned itineraries, AMap walking routes, normal/Demo position updates, trails, arrival processing, and bounded Super Agent Loops for initial AI trip planning, itinerary proposals, and conversational itinerary revisions. AI revisions use the current activity or an explicitly selected pending candidate, may search additions through the Places Provider, and remeasure affected routes. The web client also supports manual add, remove, reorder, day assignment, arrival time, and visit duration edits. Both edit paths create a candidate version and require explicit acceptance. Travel expense budgeting has been removed from planning and itinerary editing. Trail clearing deletes only the selected exploration session's TrailPoint records. The browser restores a sanitized snapshot of the latest workflow for display without re-executing it. No verified attraction-photo source is currently configured, so place pages use a labeled placeholder. Guide/knowledge retrieval is not implemented. The browser map requires a browser AMap JavaScript key and successful map container initialization.
