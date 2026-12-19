# Agent Loop 性能诊断与优化报告

验收日期：2026-12-18（Asia/Shanghai）

## 结论

本轮确认主要瓶颈在 OpenAI-compatible Provider 往返，而不是本地上下文准备、Discovery/Route 业务计算或高德路线调用。已缩减可证明重复的模型输入，并保留 Super Agent 动态决策、Discovery、Route、WorkflowCriticAgent、Critic findings 反馈、8 轮上限和 90 秒 Loop deadline。

真实完整规划仍未通过。最新真实请求中的 Super Agent 和 Discovery 阶段完成，WorkflowCriticAgent 请求在 Provider 30 秒单次请求上限处超时。请求耗时 78.608 秒，未执行 Route Agent，未生成候选行程。因此本报告不将单项 Provider 成功表述为完整规划成功，也不把本轮优化描述为已达成 90 秒内完成目标。

## 原始基线与瓶颈

此前完整规划真实请求记录为：Super Agent 首轮 43.56 秒，Discovery Agent 17.83 秒，首轮 WorkflowCriticAgent 20.33 秒。第二轮 Super Agent 约 8.27 秒后受 90 秒 deadline 截止。没有 Route Agent invocation 或候选版本。

后续一次完成上下文精简后的真实尝试有更细的成功调用数据：Super Agent 17.1 秒、Discovery Agent 13.1 秒、首轮 Critic 21.1 秒、第二轮 Super Agent 13.8 秒、Route Agent 本地阶段约 0.88 秒。Discovery 取得 10 个 POI 并选择 3 个，Route 使用所选地点，两次真实高德步行路线请求成功。累计模型和业务调用约 66.5 秒后，剩余时间不足以启动下一次 Critic，因此没有候选。

该次 LLM 诊断日志分别记录 Super Agent 首轮 2,342 输入 / 107 输出 Token，Discovery 2,015 / 485，Critic 5,583 / 177，Super Agent 第二次 2,823 / 378。对应 HTTP 往返分别约 16.3、13.0、21.1、13.8 秒。可以观察到本地 Adapter/上下文准备时间相对较短，Provider 响应占绝大部分耗时。

耗时波动显著。首轮 Super Agent 从 43.56 秒降至一次尝试的 17.1 秒，说明 Provider 网络/服务端时间是主要变量，单靠代码无法保证稳定地把各次 LLM 调用压到固定延迟。Route Agent 本地阶段很短，高德路线请求不是先前超时的主因。

## 本轮真实完整请求

请求使用项目 `.env` 配置的 OpenAI-compatible `gpt-6.2-sol`、AMap Places 和 AMap Routing Provider。请求只调用一次，数据库通过 Alembic 初始化在临时隔离 SQLite 文件中。密钥未输出。Loop deadline 为 90 秒。

| 环节 | 结果 |
| --- | --- |
| Super Agent 首轮决策 | 成功，Loop Trace 记录 `decision_completed` |
| Discovery Agent / POI 搜索 | 成功，Loop Trace 记录 `tool_completed` 与 `agent_completed` |
| 首轮 WorkflowCriticAgent | 失败，OpenAI-compatible 调用本地超时，错误分类 `provider_timeout`，没有上游 HTTP 状态码 |
| Critic 调用准备时间 | 约 3.33 ms |
| Critic Provider 等待 | 约 30,286 ms，单次请求总计约 30,290 ms |
| Critic 输入上下文 | 5,297 字符；任务和系统指令合计 730 字符 |
| Critic 开始时剩余 Loop 时间 | 约 41.797 秒 |
| 后续决策 | deadline 预检拒绝启动第二轮 Super Agent，避免启动预计无法完成的请求 |
| Route Agent / 路线 Tool | 本次没有启动 |
| API 总耗时 | 78.608 秒，HTTP 200，工作流状态 `planning_failed`，终止原因 `timeout` |
| 候选行程 | 未生成 |

这次请求没有收到 Critic 的 Provider 回复，所以没有输出 Token 数。成功 LLM 调用的 Token 记录见上节的前序计时样本。当前设置为 WARNING 的真实运行没有记录成功调用的 INFO 诊断字段，因此本次只能从工作流 trace 得出 Super Agent 与 Discovery 已成功，不能伪造它们的单独耗时或 Token 数。

## 修改内容

- `city_quest/providers/llm/openai_adapter.py`：当 `Task` 与结构化 context 中的 `instruction` 完全相同时，仅在发给模型的 JSON context 中删除重复副本；独立的 Task 保留。请求校验语义及其他 context 字段不变。
- `city_quest/agents/trip_planning.py`：Super Agent 的 Route 输入合同从嵌入完整 Pydantic JSON Schema 改为列出必要的 day/stop 字段，Route Agent 仍使用原 Pydantic Schema 校验真实参数。
- `tests/unit/test_llm_provider.py`：验证重复 instruction 只发送一次，其他 context 数据仍发送。
- `tests/integration/test_ai_trip_planning.py`：修正 Critic 测试通过 `actor` 查找 Discovery 证据的方式，避免把 Route Critic 子结果误认成 Discovery 结果。

此前已在当前工作树实现并保留的性能诊断/时限协调包括：LLM 请求开始完成时间、Provider/模型、Token 使用量、上下文与 Schema 大小、HTTP 往返、本地开销、重试、异常和 Loop 剩余时间的脱敏日志；Provider 请求 timeout 与剩余 Loop deadline 联动；预估剩余时间不足时不启动下一次 Agent 或 Critic；Super Agent state 避免重复保存完整旅行请求；Critic 只接收其审核需要的结构化证据。此轮没有修改总 timeout、重试预算上限、模型、API Key、数据库 Schema 或前端。

本任务涉及的代码和验证文件如下：

| 文件 | 作用 |
| --- | --- |
| `city_quest/agents/orchestrator.py` | Loop deadline 预检、最近调用耗时估算、Critic 输入证据裁剪和调用诊断上下文 |
| `city_quest/agents/runtime.py` | Agent 本地准备与 Provider 调用耗时诊断 |
| `city_quest/agents/implementations.py` | Super Agent 输入上下文边界 |
| `city_quest/agents/trip_planning.py` | 规划 Prompt 与传给 Critic/Super Agent 的上下文收敛、Route 输入合同 |
| `city_quest/providers/contracts.py` | Provider 请求中传递 Loop 剩余时间 |
| `city_quest/providers/llm/openai_adapter.py` | Provider 计时、Token、重试和 deadline 诊断，以及重复 instruction 裁剪 |
| `city_quest/core/logging.py` | Agent/Provider 诊断字段白名单 |
| `tests/unit/test_agent_workflow.py` | Loop 性能边界和诊断测试 |
| `tests/unit/test_llm_provider.py` | 验证模型请求不会重复发送相同 instruction |
| `tests/integration/test_ai_trip_planning.py` | 验证规划证据上下文；按 Agent actor 定位 Discovery evidence |
| `docs/AGENT_LOOP_PERFORMANCE_OPTIMIZATION_REPORT.md` | 本报告 |

## 单项真实 Provider 结果

- OpenAI-compatible LLM：此前最小结构化调用成功，且真实完整请求中的 Super Agent 与 Discovery 调用都至少成功返回过。最新完整请求的 Critic 请求超时，HTTP 状态码未知，因为客户端未收到 HTTP 响应。
- AMap POI：前序真实单项请求返回 10 条 Provider POI，`is_mock=false`；后续 Discovery 选择子集。自动化测试之外的该结果不来自 Mock Provider。
- AMap 步行路线：前序真实单项及一次完整规划尝试中，Route Agent 收到 Discovery 已选地点，两次真实步行路线请求成功，Provider 标记为非 Mock。
- 真实完整规划：失败。多次请求均未在 90 秒内走完最终 Critic 审核并生成候选。最新一次在首轮 Critic 阶段终止。

## 自动化验证

- 全量 pytest：164 passed，153.51 秒。
- 定向 Provider 与旅行规划测试：19 passed，22.68 秒。
- TypeScript：`npm run check` 通过。
- 前端生产构建：`npm run build` 通过，Vite 8.4.4 构建完成。
- Python 编译：`python -m compileall -q city_quest tests` 通过。
- Alembic：`alembic check` 返回 `No new upgrade operations detected.` 没有数据库模型或 Migration 变化。

## 未解决事项

- 在当前 Provider 响应延迟下，完整真实规划未能于固定 90 秒内完成，因而没有候选行程可验证日期覆盖、全部约束、用户确认状态或最终 Critic 接受。
- 最新真实请求中 Critic 等待到自身 30 秒上限才超时。当前实现只根据历史调用耗时预判 Agent/Critic 是否值得启动；首次 Critic 尚无历史样本，无法在启动前知道该次服务端延迟。
- 最新真实请求没有成功响应 Token 用量，成功调用计时以此前有完整日志的真实样本为准。要使 WARNING 级别日志环境也保留 INFO 诊断，需单独调整观测配置。本轮没有擅自修改用户环境配置。
- 由于真实完整链路失败，优化后的耗时对比不能宣称端到端成功或稳定满足 deadline。

本轮没有开发前端、恢复预算、使用 Mock 冒充真实 Provider、延长 deadline、修改数据库结构、清空数据库或修改旧项目。真实完整规划目标仍待解决。

当前 `city-quest` 目录没有 `.git` 元数据，故无法生成或核对 Git diff。本轮改动清单根据实际编辑和验证的文件整理。执行过程中没有访问或写入旧 Decision Time Machine 项目。
