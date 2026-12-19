# Phase C 完成报告

## 交付范围

Phase C 建立了通用 Multi-Agent + Workflow 运行基础，不实现城市探索业务 Agent 或地图功能。实际应用代码全部位于 `city_quest/`，旧 Decision Time Machine 项目及其旧 SQLite/归档均未修改。

## 最终新增目录

```text
city_quest/
  agents/
    schemas.py
    runtime.py
    implementations.py
    orchestrator.py
  tools/
    registry.py
    defaults.py
  skills/
    loader.py
    city_quest_general.md
    tool_use_safety.md
    source_integrity.md
  mcp/
    client.py
    server.py
  providers/llm/
    base.py
    factory.py
    openai_adapter.py
  runtime.py
tests/
  unit/
    test_agent_workflow.py
    test_tool_registry.py
    test_skills_loader.py
    test_llm_provider.py
  integration/
    test_mcp_protocol.py
```

## 模块行为

- **LLM Provider**：Provider Protocol 返回结构化 Pydantic 输出和调用记录。OpenAI Adapter 使用 AsyncOpenAI structured parsing，支持 timeout、稳定错误分类、最大重试次数和 backoff。无凭证时返回 `provider_not_configured`。没有 API Key 的应用启动正常。
- **Agent Runtime**：统一 schema、不可变执行上下文、实际 Skill 加载、结构化输出校验和调用记录。Super Agent 用显式 Workflow 调用 ToolCallingAgent，接收其 Registry 工具结果，再调用 WorkflowCriticAgent 检查工具记录。失败或超时会成为有 correlation ID 的 task/Agent failure，Critic 仍接收 failure evidence。
- **Tool Registry**：注册项有描述、Pydantic 输入/输出模型、权限、执行函数、timeout、来源和 mock provenance。Registry 先做 allowlist/权限检查，再验证参数、执行、验证返回 schema 并存审计记录。LLM 不能执行任意 Python、shell 或 SQL。
- **Skills Loader**：安全解析 Markdown YAML frontmatter，检查 slug、版本、内容、启用状态、Agent 范围和根目录边界。Skills 作为规则注入 Agent Prompt，不解释执行文件内容。
- **MCP**：官方 MCP SDK 的 stdio ClientSession 调用独立 FastMCP Server。Client 发现远端工具 input/output schema，把远端工具注册为独立 `mcp.<server>.<tool>` Registry Tool，并赋予专属权限。远端调用仍经过本地 Registry 的参数、权限、timeout 和日志边界。
- **默认 MCP 示例工具**：`get_provider_readiness` 只报告配置状态，不调用或伪装成地图、地点、路线服务。

## 执行证据

测试 `test_super_agent_calls_child_agent_tool_and_critic_with_trace` 使用明确标记 `is_mock=true` 的本地 test LLM 生成结构化 `AgentToolPlan`。实际 Tool Registry 调用 Python `normalize_user_text`，返回规范化文本，再把 invocation ID 和工具输出交给 Critic。断言确认两个不同 Agent 均被真实调用、工具输出为 `one two`、review 包含同一 invocation ID，且 task/request/correlation ID 被保留。

MCP 集成测试实际通过 stdio 启动独立 FastMCP 子进程，初始化协议会话、发现 schema、经 Registry 调用远程 readiness tool，并检查返回 `provider_not_configured`。测试另验证 MCP 专属权限拒绝、schema 不合法失败和桥接关闭时注销远端工具。没有地图 API 或真实付费 LLM 请求。

## Phase C 验收

- 环境：Python 3.11.16，依赖通过 `uv.lock` 固定，`uv sync --locked` 成功。
- 命令：`uv run pytest -q`。
- 测试：**39 passed，0 failed**。其中 Phase B 原有 18 项继续通过。
- OpenAI no-key：`build_llm_provider` 返回明确未配置 Provider，真实调用抛出 HTTP 503 / `provider_not_configured`，无响应伪造。
- Provider Adapter：测试 schema 成功返回、一次有界重试、无效结构不重试，以及鉴权/速率限制错误分类。
- Tool Registry：测试成功执行、未知工具拒绝、权限拒绝、输入 schema 拒绝、handler timeout 和无效输出拒绝。
- Orchestrator 越权计划：Agent 请求未注册工具时被 Workflow 拒绝，Registry 中没有对应执行记录。
- Skills：测试 frontmatter/version/content、missing、disabled、agent scope 和路径遍历拒绝。
- MCP：真实 stdio 协议测试通过。
- 编译：`uv run python -m compileall -q city_quest tests alembic` 通过。

`AgentRuntime` 在 FastAPI startup composition 中构造，无 Key 时不连接网络；shutdown 关闭可选 MCP/Provider 资源。SQLite 默认库仍通过迁移检查，Phase B 数据表没有变化。

## 本阶段未实现

无真实 LLM 网络调用验收（避免付费 Key）、高德 POI/路线服务、Knowledge Search、Place/Exploration 领域模型、Discovery/Route/Guide/Task 业务 Agent、地理处理、移动、Trail、Geofence、行程提案和 REST 领域 API。这些不属于 Phase C 交付。

## Phase D 后续范围

按 CITY QUEST 原规格实施地点模型、坐标系统声明、可替换 Places/Routing/Knowledge Provider、长沙 verified seed/import 框架，再实现动态周边发现阈值、去重、发现状态与事件。真实 Provider 只有在供应商能力/坐标系/许可和用户本机密钥确定后才接入。Phase D 启动须先审核并批准。
