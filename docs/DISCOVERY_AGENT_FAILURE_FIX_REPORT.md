# Discovery Agent Provider 注入与执行失败专项报告

## 根因诊断

### Provider 显示 `unknown`

当前代码没有 Discovery Agent Provider 注入缺失。`AgentRuntime` 创建一个 `self.provider`，Super Agent 和 WorkflowCriticAgent 共用该 Provider；初始规划创建 Discovery Agent 时也传入 `DiscoveryAgent(runtime.provider, runtime.skills)`。隔离真实调用确认 `discovery_agent.provider is runtime.provider`，实际 Provider 为 `openai`，Model 为 `gpt-6.2-sol`。

浏览器 trace 中的 `unknown` 来自运行服务进程过旧。监听 8000 的 Uvicorn 进程创建于 2026-12-18 08:31，而当前 `trip_planning.py`、`orchestrator.py` 和相关修复文件的修改时间分别晚于该进程创建时间。该进程没有重新加载当前代码，所以其旧异常包装/调用记录仍显示 `provider_name=unknown`。

### Discovery 在 Tool 前失败

当前业务入口执行顺序是 Super Agent 决策 → Discovery handler 校验 `{topics: [...]}` → Registry 执行 `search_travel_places` → 持久化真实 POI → Discovery Agent 用 LLM 筛选已返回地点 → 把结构化结果作为 child result 返回 Super Agent。Discovery Agent 本身负责筛选已搜索证据，不直接决定调用 POI Tool，因此实际代码顺序是 Tool 在先、Discovery Agent LLM 在后。

用户给出的最新浏览器 trace 没有包含原始异常消息，无法仅靠该 trace 重新确定其异常文本。当前代码已将无效 topic 输入作为 `invalid_agent_arguments` 拒绝，不会包装成 `agent_failed`。更早对同一旧服务路径进行的真实复现记录到 `ValueError: Discovery Agent requires one to four available topic IDs.`，发生在 `ToolRegistry.execute()` 之前。这与浏览器中的零 Tool 记录和重复 `agent_failed` 相符。结合旧服务进程未重启的证据，当前浏览器仍执行旧 Discovery handler 是最符合现有证据的根因。该旧异常不是由 Discovery LLM 请求或 POI Provider 失败造成。

## 修改内容

- `city_quest/agents/orchestrator.py`：通用子 Agent 异常日志现在记录异常类型、脱敏错误摘要、Agent、Provider、Model、阶段、耗时、Loop iteration 和重试状态。失败 invocation 使用实际 Runtime Provider 名称和 Model，不再落为 `unknown`。Super Agent 的 Provider timeout invocation 也保留模型和耗时。
- `tests/unit/test_agent_workflow.py`：验证子 Agent 失败记录 Provider、错误摘要脱敏，以及 timeout 记录包含 Provider 和耗时。
- `docs/DISCOVERY_AGENT_FAILURE_FIX_REPORT.md`：记录此次运行实例诊断和端到端真实验证。

Discovery Agent、Runtime Provider 装配、Tool 注册、数据库、行程流程和前端业务功能没有改动。最大 8 轮和 90 秒 Loop 时限保持不变。

## 真实 Provider 验证

验证使用本地已配置 Provider、真实 LLM 和真实高德 Web Service。真实调用没有使用 Mock。

1. 高德 POI Tool：`search_travel_places` 经 Registry 执行成功，AMap `/v3/place/text` 返回 HTTP 200、5 条地点，`is_mock=false`。
2. Discovery Agent LLM：使用 `openai / gpt-6.2-sol` 一次 structured-output 请求成功，解析为有效 `DiscoveryAgentOutput`，从 5 条候选筛选出 4 条。
3. Runtime 与 Super Agent 交接：一次真实完整 API 请求中，Super Agent 首轮成功，POI Tool 成功，Discovery Agent invocation 成功并返回 Loop。Trace 中有一条 `search_travel_places: succeeded`，Discovery Agent 使用 `provider=openai`、`model=gpt-6.2-sol`。
4. 完整 AI 多日规划：未生成候选。该单日最小请求在 Discovery 和首轮 Critic 成功后，第二轮 Super Agent 决策到达现有 90 秒 Loop deadline，API 耗时 90.108 秒，terminal reason 为 `timeout`。该验证使用 `public_transport`，未调用步行路线 Provider。Discovery 阶段及 POI Tool 已通过，剩余问题是多个真实结构化 LLM 调用共同消耗同一 Loop 时间预算。本任务没有延长超时。

在本次隔离真实运行中，Discovery 没有失败，也没有 Route Agent 调用或候选行程写入。

## Timeout 观察

Loop deadline 从首次 Super Agent 决策前开始，Discovery LLM、Critic、后续 Super Agent 决策共用同一总时限。隔离完整请求在约 90.1 秒到期，记录为第二轮 Super Agent timeout。早先浏览器中的第三轮 timeout 发生在旧 Discovery 连续失败并反复调用 Critic 后，故前两轮失败和审查占用了剩余时间。现有 trace 没有保存那次旧进程每个 LLM 调用的逐项耗时，因此不能补写精确分项数值。

## 自动化测试

- 定向测试 `uv run pytest -q tests/unit/test_agent_workflow.py tests/integration/test_ai_trip_planning.py`：16 passed。
- 全量 `uv run pytest -q`：157 passed，0 failed，312.35 秒。
- `uv run python -m compileall -q city_quest alembic tests`：通过。
- `npm run check`：通过。
- 隔离新服务 `/health/ready`：HTTP 200。
- 无数据库 Migration 变更。

## 服务状态和未解决事项

8000 端口的旧服务仍在运行，浏览器仍会访问该旧进程。尝试重启已运行服务的命令被自动执行审查拦截，未终止该进程。为验证当前代码，已在 8001 启动当前代码服务，`/health/ready` 返回 HTTP 200；验证结束后已关闭 8001 服务。

用户需要重启 8000 上的旧后端后，浏览器才会加载已修复代码并获得实际 Provider/Model 失败记录。完整真实旅行规划尚未成功，原因是当前真实 LLM 的多轮请求在现有 90 秒总 deadline 内未全部完成。本任务没有修改超时设置，也没有修改其他产品功能。
