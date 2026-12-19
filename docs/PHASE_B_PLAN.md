# Phase B — CITY QUEST 项目骨架计划

## 目标

在全新的 `city-quest/` 根目录建立可独立运行和测试的 Python 3.11+ FastAPI 服务、配置/日志/错误/request ID、SQLAlchemy 2 数据层、Alembic 迁移、Provider Protocol、health endpoint、`.env.example` 和 pytest 基础。Phase B 不实现地点搜索、Agent 业务编排、MCP 迁移、移动、行程、知识、或任何前端页面。

Phase B 不读取旧 `.env`、不导入旧数据库、不使用旧项目的 Python path，也不改旧仓库。旧数据库备份和恢复验证已在 Phase A 完成。新数据库文件与 Alembic migration 在 `city-quest/data/` 内单独创建。

## 预计文件

```text
city_quest/main.py
city_quest/api/health.py
city_quest/core/config.py
city_quest/core/logging.py
city_quest/core/errors.py
city_quest/core/ids.py
city_quest/db/base.py
city_quest/db/session.py
city_quest/db/models/base.py
city_quest/repositories/health_repository.py      # 仅当 health 需要 DB 探测
city_quest/providers/places/base.py
city_quest/providers/routing/base.py
city_quest/providers/knowledge/base.py
city_quest/providers/llm/base.py
tests/conftest.py
tests/unit/test_config.py
tests/unit/test_request_context.py
tests/integration/test_health.py
tests/integration/test_database.py
tests/contract/test_provider_protocols.py
alembic.ini
alembic/env.py
alembic/versions/<initial_city_quest_schema>.py
.env.example
.gitignore
pyproject.toml
README.md
```

不为不存在的 Entity 提前创建迁移表。Phase B 的初始 migration 可建立统一 migration 环境和最小 metadata 基表，Place/Session 等真实表随 Phase 2 领域模型一起增加。健康 API 同时区分进程存活和数据库就绪状态。

## 配置与依赖

- 新 Settings 只从新项目环境变量和本地 `.env` 加载，具有 Pydantic 验证和安全 repr/日志策略。
- `.env.example` 只放 `APP_ENV`、`DATABASE_URL`、`LOG_LEVEL`、`LLM_PROVIDER`、`OPENAI_API_KEY`、`OPENAI_MODEL`、`OPENAI_BASE_URL`、`AMAP_WEB_SERVICE_KEY` 等变量名和空值/安全示例。没有密钥。
- LLM/POI/Route/Knowledge Provider Protocol 声明输入输出、错误类型和 capability；未配置 adapter 的真实调用返回稳定 `provider_not_configured`，Phase B 不返回 demo POI。
- `pyproject.toml` 作为单一依赖和 pytest 配置来源。只安装 FastAPI、Uvicorn、Pydantic、SQLAlchemy 2、Alembic、pytest 和项目确实使用的配置/日志库。Phase B 不因为迁移某模块而引入 LangGraph 或旧 Streamlit/Plotly。
- 城市 Provider Key 留在本机 `.env`，到 Phase 2 Provider 接入前才需要用户配置；Phase B 可无 Key 测试和运行。

## 验收

1. 在新目录创建独立 Python 3.11 虚拟环境并从锁定/约束依赖安装，不依赖旧 `.venv`。
2. `python -m pytest -q` 覆盖 settings、health、错误格式/request_id、DB session 和 Provider 未配置状态。
3. 对临时 SQLite 连续运行 `alembic upgrade head` 两次且结果一致，执行 `alembic check` 或等价 schema 对照。
4. `uvicorn city_quest.main:app --host 127.0.0.1 --port 8000` 启动成功；`GET /health` 和 `/openapi.json` 返回预期；DB 不可用时 readiness 返回明确状态。
5. `rg`/依赖检查确认 City Quest 包没有从 `decision-time-machine` 导入任何模块，也没有读取旧项目 `.env` 或数据库。
6. `.env.example` 可复制但不含秘密，`.gitignore` 排除 `.env`、虚拟环境、City Quest 数据库和日志，并保留 Alembic migration。
7. 新项目只含设计文档、归档数据库及 Phase B 明确新增文件，不含旧仓库复制品或前端代码。

## Provider 方向

POI 与路线先评估高德的大陆服务和 GCJ-02 坐标约定，二者使用独立 Protocol/Adapter。Knowledge 独立于地图与 LLM Provider，可先支持来源登记和显式未配置状态。LLM Protocol 支持结构化 Pydantic 输出并可替换供应商。Phase B 只建立接口和未配置契约，Phase 2 才以官方文档和用户 Key 验证真实服务。

## Phase B 完成报告模板

阶段结束时记录新增文件、依赖、关键流程、启动命令、迁移重复运行结果、pytest 数量/结果、HTTP 状态、未配置 Provider 表现、未完成项和 Phase C 计划。测试失败应先修复再申请进入 Phase C。
