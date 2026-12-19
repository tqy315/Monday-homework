# Phase A — 旧项目审计与迁移设计

## 范围

旧参考项目：`D:\vscode\project\agent-Monday\decision-time-machine`

新项目：`D:\vscode\project\agent-Monday\city-quest`，已确认是旧项目的同级目录。Phase A 新建了设计文档目录和仅含旧 SQLite 备份的归档目录，没有复制旧仓库，也未改动旧项目文件。

审计基于 Python 3.11.16 的旧 `.venv`、代码读取、包元数据、测试名与基线运行。旧 `.env` 从未读取。旧项目没有 Git 元数据。旧项目全量测试：`46 passed`。该虚拟环境可运行测试，但 `python -m pip` 不可用；新项目用自己的可复现依赖清单和虚拟环境，不依赖旧 `.venv`。

## 迁移矩阵与文件级映射

| 旧文件/路径 | 旧依赖关系 | 结论 | 新项目目标与适配 |
| --- | --- | --- | --- |
| `llm/provider.py` | Pydantic、OpenAI SDK、`config.settings.Settings` | 迁移接口思想与结构化输出边界，不复制旧 settings/model 绑定 | `city_quest/providers/llm/base.py`, `openai_adapter.py`；加入 timeout、错误归一化、显式未配置状态，Provider config 由新 Settings 注入 |
| `agents/base_agent.py` | `llm.provider.LLMProvider`、Pydantic、以 `__file__` 推导根目录后读 `skills/*.md` | 执行时加载 Skill、结构化输出验证和耗时记录模式已重构 | `city_quest/agents/runtime.py`, `city_quest/skills/loader.py`；显式路径、Skill 名称/版本记录、request/correlation ID 和 provider 调用记录 |
| `agents/super_agent.py` | `agents/__init__.py` 导出的 DTM Agent、线程池、旧 Pydantic 输出 | 保留显式调度经验；DTM 的四轮创业分析不迁移 | `city_quest/agents/orchestrator.py`, `implementations.py`；目前真实调度 ToolCallingAgent、Registry 工具执行和 Critic，支持超时与失败隔离 |
| `core/orchestrator.py` | SuperAgent、EventGenerator、SimulationEngine、MCP Client；MCP 故障降级记录，模型失败包装异常 | 不迁移整体类。保留错误映射/故障隔离的思路，去掉 DTM 调用链 | 新 `city_quest/agents/orchestrator.py` 作为 use-case workflow；Provider/MCP 错误由新错误类型和 trace 统一处理 |
| `agents/optimist_agent.py`、`pessimist_agent.py`、`economist_agent.py`、`future_self_agent.py`、`premortem_agent.py`、`event_generator.py`、`critic_agent.py` | 旧 `models/agent_output.py`、决策/模拟 schema、旧 Skills、预算 Tool | 不迁移实现。仅可借鉴 Critic 结构化输出模式 | 全部由新的 Discovery/Explorer/Route/Guide/Task/Critic Agent 替代，schema 与 Skills 按 City Quest 重新设计 |
| `agents/__init__.py` | 导入并导出所有旧角色 | 不迁移 | 新 `city_quest/agents/__init__.py` 仅导出 City Quest Agent |
| `mcp/mcp_client.py` | 官方 `mcp` SDK 的 ClientSession/stdio、`sys.executable`、默认项目根目录 | 迁移协议/会话模式；不沿用旧 cwd 隐式依赖和同步 event loop wrapper | `city_quest/mcp/client.py`；显式 server config/stdio lifecycle，发现 MCP schemas 并以独立 `mcp.*` Tool 适配到权限 Registry |
| `mcp/mcp_server.py` | 官方 FastMCP、静态 DTM 风险/决策函数 | FastMCP lifecycle 重写；旧工具数据完全不迁移 | `city_quest/mcp/server.py`；只报告 provider readiness，不接 POI/路线/静态地点结果 |
| `config/settings.py` | Pydantic BaseModel/env、python-dotenv；含 DTM 数据库和模拟参数 | 迁移验证/环境配置方式；重写字段与密钥策略 | `city_quest/core/config.py`；新 `.env.example`；字段为 app env、database URL、provider choices/keys、超时限速和日志配置 |
| `ui/pages.py` 中 `logging.getLogger` | Python 标准 logging，但仅 UI 页面局部调用 | 可复用标准库，无可迁移的集中式日志基础设施 | `city_quest/core/logging.py`, `observability/context.py`；结构化 request/correlation 字段与敏感字段过滤 |
| `tools/budget_tool.py` | Pydantic；Economist Agent 直接 import 函数 | 不迁移预算业务 | 新 `city_quest/tools/registry.py` 和各领域 Tool；建立 schema、权限、副作用、确认、timeout、审计元数据 |
| `tools/state_update_tool.py`、event/stress/scenario tools | DTM `SimulationState` 和模拟规则 | 全部不迁移；白名单/输入校验思想保留 | City Quest Service 的显式状态转换与 Tool Registry 测试 |
| `skills/*.md` | `BaseAgent` 硬编码文件名并运行时 `read_text` | 不迁移任何 DTM Skill 内容；Markdown 运行时读取方式经 frontmatter Loader 重构 | `city_quest/skills/loader.py`、`city_quest/skills/*.md`；schema/version/enabled/agent scope、路径保护、失败策略与测试 |
| `memory/database.py` | 原生 `sqlite3`，Pydantic DTM model JSON、建表/自定义迁移 | 不迁移类、schema 或数据；只参考参数化 SQL、临时 DB 测试 | SQLAlchemy 2 repositories/services，Alembic。创建全新 `data/city_quest.sqlite3` |
| `tests/test_phase3_agents.py` | DemoProvider、DTM Agent、旧 Skill/预算工具 | 不复制；Skill runtime、tool dispatch、Agent failure test 目标已重写 | `tests/unit/test_agent_workflow.py`, `test_skills_loader.py`, `test_tool_registry.py` |
| `tests/test_phase5_tools_mcp.py` | 旧预算/压力测试和真实 MCP stdio 调用 | 不迁移测试实现；保留 MCP protocol contract 的验证目标 | `tests/integration/test_mcp_protocol.py`, `tests/unit/test_llm_provider.py` |
| `tests/test_phase1_models.py`, `test_phase2_engine.py`, `test_phase6_database_ui.py`, `test_stress_condition_parser.py`, `test_app_smoke.py` | DTM schema、simulation loop、旧表、压力和 Streamlit UI | 不迁移原断言；可保留 pytest fixture 技术并重写新领域验收 | 新 Pydantic schema、API、Repository、移动/发现/行程、端到端 tests |
| `requirements.txt` | Pydantic、Streamlit、OpenAI、Plotly、pytest、MCP | 不复制旧完整依赖清单 | 新 `pyproject.toml`；仅加入 FastAPI、Pydantic、SQLAlchemy 2、Alembic、pytest、MCP SDK 与所需运行库，之后按实际 Adapter 加依赖 |
| 根 `app.py`、`ui/`、`assets/`、`ui_reference.png`、外层 `.bat` | Streamlit 和 DTM 页面 | 不迁移；新项目无 UI/旧入口依赖 | 新 `city_quest/main.py` + ASGI Server CLI；后端稳定后如需 UI 另定阶段 |
| 根 `.env` | 旧 DTM/OpenAI 变量，内容未读取 | 禁止复制 | 新项目只提交 `.env.example`；实际密钥由用户在新项目本地安全创建 |
| DTM `models/`, `core/`, `monitoring/` 及创业内容文档 | 决策模拟、分支、监控、压力测试、复盘领域 | 不迁移 | 新 domain models/services/monitoring 在 City Quest 领域重新设计 |

### 迁移依赖次序

```text
Pydantic + new Settings
  → LLM Provider Protocol + structured OpenAI adapter/error records
  → Markdown Skills Loader + typed Agent Runtime
  → Tool Registry (input/output schemas + permissions + timeout)
  → MCP Client discovery/stdio + separately namespaced Registry bridge
  → Super Agent Workflow (ToolCallingAgent → registered tool → Critic)
  → later City Quest domain Agents and Places/Route/Knowledge adapters
```

Phase C 已迁移并验证通用 Agent Runtime。它不包含 Phase D 以后的 Discovery/Route/Guide/Task 业务 Agent。MCP readiness 是唯一当前本地 MCP 示例工具，不代表 POI、地点知识或真实路线已接入。

## 不迁移内容清单

- 决策输入、未来事件、分支树、Simulation Engine、StateManager、BranchManager、终止规则和模拟监控。
- 预算计算、自然语言压力条件、压力测试、决策框架、创业风险素材和 Future Postmortem。
- DTM Agent 角色、输出话术、创业/财务/教育示例与 Skill 内容。
- Streamlit app、UI 组件/样式/图片/参考图、旧启动脚本。
- 旧 SQLite 表和旧决策模拟记录。
- 旧 `.venv`、`.env`、Python 缓存和整个仓库副本。

## Phase A 数据库备份证据

归档路径：`archive/legacy-decision-time-machine/decision_time_machine_20261215T095032Z.sqlite3`。

- 来源：`D:\vscode\project\agent-Monday\decision-time-machine\data\decision_time_machine.sqlite3`
- 方式：Python `sqlite3.Connection.backup` API 在线备份。
- 源、备份和临时恢复库 `PRAGMA integrity_check` 均为 `ok`。
- 源与备份 schema 对象、每张业务表行数及行内容逻辑摘要匹配。临时库由备份再经 SQLite backup API 恢复后，完整性检查和逐表逻辑摘要再次匹配。
- 业务表计数：14 simulations、106 branches、3 stress_tests、3 postmortems。
- 归档文件大小：1,953,792 bytes。
- SHA-256：`16d97e731f18dedb4d39e046a12ad758b479e431558251d3f204b48ca5682177`。
- 机器可读检查清单：同目录 `decision_time_machine_20261215T095032Z.manifest.json`。
- 未向终端输出或人工查看模拟/复盘文本；完整备份校验会在内存逐行计算逻辑摘要。没有写回或更改旧数据库。

旧原库继续留在旧项目原位置；归档副本只在新项目，不包含旧仓库代码或密钥。该备份包含用户输入的模拟文本，必须保持本机私有，不应提交到公开 Git 或同步到非授权云端。

## Phase A 验收记录

- 已确认新项目路径为旧项目同级的 `D:\vscode\project\agent-Monday\city-quest`。
- 已完成旧项目文件/依赖关系审查，审计范围和 source-to-target 对照见本文件。
- 已完成目标架构、最终目录与后续实施步骤设计。
- 已完成 SQLite 备份与临时恢复验证。
- 旧项目代码、数据库、配置和启动脚本均未修改；没有实现应用代码或前端。
