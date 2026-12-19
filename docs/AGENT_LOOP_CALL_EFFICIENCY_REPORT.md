# Agent Loop 调用效率专项优化报告

验收日期：2026-12-18（Asia/Shanghai）

## 结果

本轮减少了旅行规划中的中间 Critic 调用，并将必去地点搜索与兴趣搜索合并为同一次 Discovery action，最多两个主题。真实调用证明第二轮 Super Agent Provider 请求仍可能耗尽 30 秒单次请求上限，因此最新完整规划没有在 90 秒内生成候选行程。

保留了动态 Super Agent、Discovery Agent、Route Agent、WorkflowCriticAgent、RouteCritic、Critic findings 回传、8 轮上限和 90 秒 Loop deadline。候选行程仍须先通过 WorkflowCriticAgent 和确定性行程/路线校验，再以 `candidate` 状态等待用户确认。

## 原有调用路径与调用次数

旅行规划原本在每个成功动作后运行 WorkflowCriticAgent。完成一个真实规划候选通常需要以下结构化 LLM 调用：

| 调用 | 数量 | 职责 |
| --- | ---: | --- |
| Super Agent | 3 | 分别动态选择 Discovery、Route 和 finish |
| Discovery Agent | 1 | 筛选 Provider 返回的地点 |
| WorkflowCriticAgent | 3 | Discovery 后、Route 后和 finish 提议后分别审核 |
| Route Agent | 0 | 依据模型提供的计划运行确定性检查和 Provider Tool，不调用 LLM |
| 合计 | 7 | 不含 Tool、数据库和确定性计算 |

POI 和路线 Tool 是独立的 Provider 请求，不计入 LLM 次数。正常规划要求的三个 Super Agent 决策仍逐轮执行，未合并为固定工作流。

## 本轮优化

### 成功动作累积后集中审核

[orchestrator.py](/D:/vscode/project/agent-Monday/city-quest/city_quest/agents/orchestrator.py) 与 [schemas.py](/D:/vscode/project/agent-Monday/city-quest/city_quest/agents/schemas.py) 增加任务级 `review_successful_actions_immediately` 设置。通用任务默认保持原行为。旅行规划将该设置关闭，成功的 Discovery 和 Route 结果先进入 Loop state，Super Agent 继续动态决定下一步。成功的 finish 提议仍触发 WorkflowCriticAgent。失败动作、无效参数和未满足必需 Agent 的 finish 仍由现有审查路径处理。

最终 Critic 输入包含 Discovery 与 Route 子 Agent 证据。若审核拒绝，findings 保留在下一轮 Super Agent context 中，Super Agent 可以修正、重试或失败。此次改动让一次候选规划的预期 LLM 调用从 7 次减为 5 次，减少的是两次对同一累积过程的中间审查。

### 合并必去地点和兴趣搜索

[trip_planning.py](/D:/vscode/project/agent-Monday/city-quest/city_quest/agents/trip_planning.py) 规定 Discovery action 每次最多接收两个主题。每个主题最多返回 10 个结果，而 Discovery Agent 输入最多容纳 20 个候选。此前四主题合同可产生最多 40 个候选，超过 Pydantic 上限并在进入 Discovery LLM 前失败。Provider 证据中的必去地点主题优先进入批次，兴趣主题可在同一批次中搜索。后续是否继续搜索仍由 Super Agent 根据返回的 Provider 和 selected-place evidence 决定。

[orchestrator.py](/D:/vscode/project/agent-Monday/city-quest/city_quest/agents/orchestrator.py) 现在在 Super Agent 的精简 Discovery 结果中保留 `required_place_ids_found`，便于模型依据必去地点证据选择 Route 或继续 Discovery。

每日地点上限仍作为上限而非目标。Prompt 说明不得仅为填满每日上限而增加 Discovery 往返。坐标、距离、路线、日期覆盖、地点来源、必去和排除规则仍由现有确定性校验与 Provider 证据约束。

## 修改文件

| 文件 | 修改 |
| --- | --- |
| `city_quest/agents/schemas.py` | 增加默认开启的成功动作即时 Critic 设置 |
| `city_quest/agents/orchestrator.py` | 支持旅行规划延后成功动作审查，提供 Discovery 的必去地点证据给 Super Agent |
| `city_quest/agents/trip_planning.py` | 旅行规划最终阶段审核设置、两主题 Discovery 上限、必去主题优先和搜索进度决策指引 |
| `tests/integration/test_ai_trip_planning.py` | 验证 Discovery/Route 证据在最终 Critic 中同时存在，必去地点进度对下一轮可见，成功规划只执行一次 Critic |
| `docs/ARCHITECTURE.md` | 记录两主题候选上限、必去搜索优先和成功动作累积到最终 Critic 的实际行为 |
| `docs/AGENT_LOOP_CALL_EFFICIENCY_REPORT.md` | 本报告 |

没有数据库模型变化或 Migration。

## 自动化验证

- 定向 Agent Loop、旅行规划和 Provider 测试：23 passed。
- 全量 pytest：164 passed，167.58 秒。
- TypeScript：`npm run check` 通过。
- 前端生产构建：`npm run build` 通过，Vite 8.4.4。
- Python 编译：`python -m compileall -q city_quest tests` 通过。
- Alembic：`alembic check` 返回 `No new upgrade operations detected.`

Agent Loop 单元测试继续验证 Critic findings 会进入后续 Super Agent 决策。旅行规划集成测试验证一条候选只调用一次最终 Critic，且 Critic 同时收到 Discovery 和 Route evidence。测试使用显式标记的 Mock Provider，不作为真实服务验收结果。

## 真实 Provider 完整规划测试

使用项目本地 OpenAI-compatible `gpt-6.2-sol`、真实 AMap POI 和 Routing Provider，并通过 Alembic 在临时隔离 SQLite 上执行。没有输出密钥。以下是实施两主题批次上限和 Critic 延后后的一次最新请求：

| 环节 | 次数 | Provider 耗时 | Provider 等待 | Token | 结果 |
| --- | ---: | ---: | ---: | ---: | --- |
| Super Agent 第 1 次决策 | 1 | 20.926 秒 | 20.051 秒 HTTP 往返 | 输入 1,891，输出 163 | 成功，选择 Discovery |
| AMap POI Tool | 2 | 工具记录可确认成功，最终摘要未保留逐次耗时 | 真实 AMap 调用 | 不适用 | 两个主题各返回 Provider 证据，`is_mock=false` |
| Discovery Agent | 1 | 20.183 秒 | 20.178 秒 HTTP 往返 | 输入 3,058，输出 682 | 成功，`is_mock=false` |
| Super Agent 第 2 次决策 | 1 | 30.008 秒 | 30.002 秒等待后本地 timeout | 超时响应无 Token 用量 | 失败，错误 `provider_timeout` |
| WorkflowCriticAgent | 0 | 未调用 | 未调用 | 无 | 按成功动作延后审核，本次未到最终审核 |
| Route Agent / AMap 步行路线 Tool | 0 | 未调用 | 未调用 | 无 | Super Agent 决策超时前未进入路线阶段 |

真实请求总耗时 **72.370 秒**。工作流 terminal reason 为 `timeout`，未创建候选行程，故无候选日期、用户确认状态或最终 Critic 结果可供验收。此次不宣称真实完整规划通过。

近期对照请求显示 Provider 延迟存在较大波动：优化前曾记录 Super Agent 首轮 43.56 秒、Discovery 17.83 秒、Critic 20.33 秒；另一次优化前 Super Agent 首轮 24.4 秒、Discovery 20.5 秒、第二次 Super Agent 14.2 秒后又调用了一轮 Discovery 25.4 秒，导致下一次决策无法启动。该次多余 Discovery 的原因是 must-visit 主题没有与兴趣主题一起进入首次 Discovery action。本轮为必去主题设置优先批次，并实测第一次 Discovery 已包含两次真实 POI 查询；随后的 Super Agent Provider 调用自身超时。

这些测量不是同一模型服务负载下的配对基准，因此只用于说明调用次数和阶段耗时，不用于声称稳定的端到端提速比例。最终请求只完成真实 POI 搜索和 Discovery，未调用路线 Provider。此前报告记录过真实 AMap 步行路线单项成功，但不替代本轮端到端路线验收。

## 未解决问题

- 最新真实规划在第二轮 Super Agent Provider 请求超时，未进入 Route 和最终 Critic，90 秒内未生成候选。
- 单次 Provider 上限仍为 30 秒。模型服务端响应可能占满当前决策预算。没有更改模型、Key、Provider 配置或总时限。
- 两个以上必去主题需要后续批次。Super Agent 必须继续检查已搜索主题，避免重复搜索，并优先完成必去证据。
- 未在本轮真实链路确认 Critic findings 拒绝最终候选后能完成修订，因为真实请求没有抵达 Critic。Mock Agent Loop 测试继续覆盖 findings 回传。
- 未在本轮真实链路验证候选日期覆盖与等待用户接受，因为没有候选产生。

本阶段没有恢复预算、删除 Agent/Critic、固定 Loop 步骤、伪造 Provider 结果、延长 deadline、修改数据库结构或清空数据库、修改旧项目、开发前端或实现其他产品功能。
