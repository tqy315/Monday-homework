# CITY QUEST 代码规模分析

统计日期：2026-12-17  
项目目录：`D:\vscode\project\agent-Monday\city-quest`

## 统计口径

按文本文件物理行统计，包含空行和注释。Python 应用统计 `city_quest/**/*.py`；测试统计 `tests/**/*.py`，并单列 Node 前端测试；前端统计 `frontend/src` 下 `.ts`、`.tsx`、`.css`；Migration 单独统计 `alembic/versions/*.py`。

排除 `.venv`、`node_modules`、`dist`、`build`、缓存、`__pycache__`、生成文件、依赖代码和文档。代码复杂度由 Python AST 分支节点计数得到，是可复算的 CC 近似值，不等同于 Radon 等工具的标准圈复杂度报告。前端只统计规模，未将 Python 复杂度算法套用于 TypeScript。

## 按目录统计

| 目录 | 文件数 | 行数 | 说明 |
| --- | ---: | ---: | --- |
| `city_quest/agents` | 9 | 3,548 | Super Agent Loop、子 Agent 和工作流协调 |
| `city_quest/api` | 7 | 444 | FastAPI 路由、请求和响应转换 |
| `city_quest/core` | 6 | 230 | 配置、错误、日志、Request ID |
| `city_quest/db` | 10 | 492 | SQLAlchemy Base、Session 和 ORM |
| `city_quest/domain` | 11 | 868 | 领域 Schema、枚举及确定性规则 |
| `city_quest/mcp` | 3 | 201 | MCP Client/Server |
| `city_quest/providers` | 15 | 1,615 | AMap、LLM、Provider 协议 |
| `city_quest/repositories` | 8 | 327 | 数据访问 |
| `city_quest/services` | 15 | 3,157 | 行程、预算、探索、发现、路线和到达业务服务 |
| `city_quest/skills` | 7 | 150 | Loader 与 Markdown Skill 文件 |
| `city_quest/tools` | 4 | 289 | Tool Registry 和注册工具 |
| `city_quest` 根目录 | 3 | 136 | 应用入口和 Runtime 组合 |
| `tests/unit` | 12 | 1,494 | 单元测试 |
| `tests/integration` | 13 | 3,382 | API、数据库和业务流程集成测试 |
| `tests` 根目录 | 1 | 32 | pytest 共享配置 |
| `tests/frontend` | 1 | 93 | Node 工作流快照测试 |
| `frontend/src` | 18 | 6,349 | React、TypeScript 与 CSS |
| `alembic/versions` | 9 | 543 | 历史数据库 Migration |

## 总体规模

| 分类 | 文件数 | 行数 |
| --- | ---: | ---: |
| Python 应用 | 93 | 11,387 |
| 前端 TS/TSX/CSS | 18 | 6,349 |
| 应用源码合计 | 111 | 17,736 |
| Python 测试与共享配置 | 26 | 4,908 |
| Node 前端测试 | 1 | 93 |
| Migration | 9 | 543 |

不含 Migration 的应用和前端源码合计为 **17,736 行**。计入 Python 与 Node 测试后为 **22,737 行**。再计入 Migration 为 **23,280 行**。文档和配置文件不计入代码规模总数。

## 最大文件排行

排行范围是 Python 应用、前端源码和 Python 测试；Migration 和 Node 测试不参与排行。

| 排名 | 文件 | 行数 | 主要职责 |
| ---: | --- | ---: | --- |
| 1 | `frontend/src/styles.css` | 2,303 | 前端全局样式 |
| 2 | `city_quest/agents/orchestrator.py` | 1,042 | 有界 Super Agent Loop、执行和审查状态 |
| 3 | `frontend/src/pages/ItineraryPage.tsx` | 1,030 | 规划、预算、手动修改和候选确认 UI |
| 4 | `city_quest/services/itineraries.py` | 825 | 行程版本、状态约束与确认 |
| 5 | `city_quest/agents/itinerary_modifications.py` | 748 | 对话式行程修改 Workflow |
| 6 | `city_quest/agents/routes.py` | 606 | Route Agent 和路线工作流 |
| 7 | `city_quest/providers/places/amap.py` | 554 | AMap POI 请求、解析和错误处理 |
| 8 | `city_quest/agents/trip_planning.py` | 532 | AI 多日行程规划 Workflow |
| 9 | `tests/integration/test_ai_trip_planning.py` | 525 | 多日规划及预算重评估集成测试 |
| 10 | `city_quest/providers/routing/amap.py` | 511 | AMap 步行路线请求和响应映射 |
| 11 | `city_quest/services/budgeting.py` | 452 | 确定性预算计算和重评估数据 |
| 12 | `frontend/src/pages/MovementPage.tsx` | 440 | GPS/Demo 移动、轨迹和到达交互 |
| 13 | `tests/integration/test_itinerary_revisions.py` | 423 | AI/手动行程修改集成测试 |
| 14 | `city_quest/services/explorations.py` | 407 | 探索会话、位置更新和 Demo 移动 |
| 15 | `tests/integration/test_itineraries.py` | 403 | 行程状态、版本约束和确认测试 |

最大文件集中在 Agent Loop、行程状态机、旅行规划 UI 和全局样式。行数体现维护面大小，不单独证明代码质量或应拆分。

## 核心模块规模

| 核心模块 | 文件数 | 行数 | 观察 |
| --- | ---: | ---: | --- |
| Agent | 9 | 3,548 | 占 Python 应用约 31.2%，涵盖通用 Loop 和多个产品工作流 |
| Service | 15 | 3,157 | 占 Python 应用约 27.7%，承担确定性领域逻辑 |
| Provider | 15 | 1,615 | 两个 AMap Adapter 与 LLM Adapter 是主要实现 |
| Domain | 11 | 868 | 数据契约和规则，较集中 |
| ORM/Database | 10 | 492 | ORM 和 Session 基础 |
| API | 7 | 444 | Router 相比 Service/Agent 较薄 |
| Tool Registry | 4 | 289 | Registry 为统一执行与权限边界 |
| MCP | 3 | 201 | 官方 SDK Client 与独立 Server |

## 测试占比

- Python 测试与共享配置为 4,908 行，是 Python 应用 11,387 行的 **43.1%**。
- Python 测试行数占 Python 应用、前端源码和 Python 测试总行数的 **21.7%**。
- Python 与前端应用源码合计 17,736 行。Python 测试相当于应用源码的 **27.7%**。
- Node 快照测试另有 93 行；按 Python 和 Node 测试合计 5,001 行计算，占应用源码加测试的 **22.0%**。
- 测试目录有 12 个 unit 测试文件、13 个 integration 测试文件、1 个 `conftest.py` 和 1 个 Node 测试文件。最近已实际收集 162 个 pytest 用例，Phase 7 全量运行结果为 162 passed、0 failed。

行数占比不能代替覆盖率。当前测试规模说明有相当一部分代码用于验证 Provider 契约、行程版本、Agent Loop、位置和 API 行为。

## Python 代码复杂度

对 `city_quest` 的 Python 函数使用 AST 统计函数内 `if`、循环、异常分支、布尔运算分支、条件表达式和推导式过滤条件。每个函数起始复杂度计 1；嵌套函数单独统计，不计入外层函数。总计分析 469 个函数：

| 指标 | 结果 |
| --- | ---: |
| 函数平均分支复杂度近似值 | 3.70 |
| 分数 ≥ 10 的函数 | 38 |
| 分数 ≥ 20 的函数 | 12 |

分数最高的函数如下。

| 函数 | 文件和行 | 近似复杂度 |
| --- | --- | ---: |
| `BudgetService.calculate` | `services/budgeting.py:105` | 64 |
| `SuperAgentOrchestrator.run` | `agents/orchestrator.py:87` | 61 |
| `ArrivalService._process` | `services/arrivals.py:146` | 35 |
| `ItineraryRevisionWorkflow._compare` | `agents/itinerary_modifications.py:740` | 28 |
| `AmapRoutingProvider._parse_response` | `providers/routing/amap.py:332` | 24 |
| `RoutePlanningService.plan_remaining` | `services/route_planning.py:104` | 24 |
| `RouteAgent` 多日路线规划函数 | `agents/trip_planning.py:215` | 23 |
| `ItineraryService._validate_candidate` | `services/itineraries.py:648` | 23 |
| `SuperAgentOrchestrator._execute_action` | `agents/orchestrator.py:465` | 21 |
| `RouteAgent.propose_addition` | `agents/routes.py:367` | 21 |

这些高分函数覆盖预算规则、Loop 状态机、到达事务、Provider 解析和行程保护等领域边界。它们值得在后续修改中保持聚焦测试；不能单凭该近似分数决定拆分，因为参数化和连续校验分支会提高分数，且此次未以标准 CC 工具复核。

## 规模解读

当前代码规模主要由两个方面构成：一是完整产品流程，包括多日规划、预算重评估、行程版本、移动、轨迹和到达；二是围绕 Provider、Agent、MCP、Tool 权限和数据边界的验证代码。行数较大的模块集中在 `orchestrator.py`、`itineraries.py`、`ItineraryPage.tsx` 和全局 CSS。建议后续按职责边界逐步维护，不以行数本身作为删除依据。
