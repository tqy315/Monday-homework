# LLM Provider 延迟与 90 秒规划可行性报告

验收日期：2026-12-18（Asia/Shanghai）

## 结论

当前真实 OpenAI-compatible Provider 可以完成单次 Super Agent、Discovery Agent 和 WorkflowCriticAgent 请求，但不能据现有测量稳定支持 90 秒内完成五次必要的 LLM 请求。高德 POI 与步行路线请求只占几百毫秒，主要瓶颈是 LLM Provider 的 HTTP 等待时间。

本轮没有修改业务架构、Loop、Agent、Critic、数据库或前端。没有延长 90 秒 deadline，没有删除审核或使用 Mock 结果代替真实 Provider。

## 实际连接和请求配置

使用项目根目录 `.env`，只记录配置状态：

| 项目 | 状态 |
| --- | --- |
| LLM Provider | `openai`，已配置 |
| 模型 | `gpt-6.2-sol` |
| OpenAI-compatible Base URL | 已配置，具体地址不写入报告 |
| LLM 单次 timeout | 30 秒 |
| LLM 最大重试 | 1 次，按剩余 Loop 时间动态限制 |
| Loop 总 deadline | 90 秒 |
| Places Provider | `amap`，已配置 |
| Routing Provider | `amap`，已配置 |
| AMap 单次 timeout | 10 秒 |
| AMap 最大重试 | 2 次 |

OpenAI Adapter 使用 `chat.completions.parse` 和 Pydantic structured output。SDK 自身 `max_retries=0`，项目层负责有界重试。请求携带模型、system/user messages、结构化 response format 和 Pydantic schema。未记录 API Key、Authorization Header 或完整请求 URL。

Loop 剩余时间会传给 Adapter。剩余时间不足时，Adapter 会减少重试并缩短本次请求窗口。Orchestrator 也会根据已完成的同类 Agent 时长，在启动下一次请求前做 deadline 预检。

## 真实 LLM 单项重复测试

使用当前正式配置，直接调用 OpenAI Adapter，使用代表性的 Super Agent、Discovery Agent 和 WorkflowCriticAgent 结构化输入。每类调用两次，均为真实请求，`is_mock=false`，没有写入业务数据库。

| Agent | 第 1 次 | 第 2 次 | 平均 | 成功率 | 输入 Token | 输出 Token |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Super Agent | 19.586 秒 | 13.508 秒 | 16.547 秒 | 2/2 | 899 / 899 | 182 / 196 |
| Discovery Agent | 15.776 秒 | 19.391 秒 | 17.583 秒 | 2/2 | 870 / 870 | 301 / 326 |
| WorkflowCriticAgent | 20.527 秒 | 23.724 秒 | 22.126 秒 | 2/2 | 4,746 / 4,746 | 338 / 339 |

每次均为 1 次 Adapter attempt，没有重试或排队重试。单项脚本的返回耗时由 Adapter 记录。现有 Adapter event hook 会分别记录 HTTP 往返和本地开销。此前同一真实环境的详细日志显示，LLM 请求的本地 Agent 准备通常约 2.7–4.6 ms，HTTP 往返占绝大部分总耗时。最近一次完整请求的 Critic 日志也显示本地准备约 3.33 ms、Provider 等待约 30,286 ms。

本轮没有证据表明本地数据库、Pydantic 校验或 Prompt 序列化造成排队。OpenAI 请求日志中的本地准备时间为毫秒级，Provider 等待为秒级。

## 真实 AMap 请求

使用真实 AMap Web Service，执行两次关键词 POI 搜索和一次步行路线请求。结果均为 `is_mock=false`，HTTP 状态均为 200，单次 attempt。

| 操作 | 次数 | 实测耗时 | 结果 |
| --- | ---: | ---: | --- |
| 关键词 POI 搜索“岳麓山” | 1 | 0.463 秒 | 10 条 Provider 地点 |
| 关键词 POI 搜索“岳麓山” | 1 | 0.320 秒 | 10 条 Provider 地点 |
| 步行路线 | 1 | 0.230 秒 | 1,467 米、1,174 秒，真实路线 |

AMap 没有成为五次 LLM 规划预算的主要瓶颈。多地点规划增加的若干步行路线请求仍明显小于一次 LLM 请求。

## 五次 LLM 请求的时间预算

当前优化后的完整规划通常需要动态 Super Agent 决策、Discovery、后续 Super Agent 决策、Route 后的动态决策或 finish 决策以及最终 WorkflowCritic 审核。实际调用顺序由 Super Agent 决定，以下是可行性估算，不是固定工作流承诺。

用本轮两次单项样本的平均值估算三次 Super Agent、一次 Discovery、一次 WorkflowCritic：

```text
3 × 16.547 + 1 × 17.583 + 1 × 22.126 = 89.35 秒
```

这已经没有为 AMap、数据库、确定性 RouteCritic、网络抖动和响应解析留下可靠余量。按本轮单项样本的慢值估算：

```text
3 × 19.586 + 19.391 + 23.724 = 101.87 秒
```

即使使用较快样本组合，五次 LLM 请求也可能接近或超过 90 秒。此前真实完整规划还出现过 Super Agent 43.56 秒、Discovery 17.83 秒和 Critic 20.33 秒的更慢波动。当前 Provider 因此不能被认定为稳定满足五次调用的 90 秒预算。

## 完整规划实测证据

前一轮真实完整规划在 90 秒内未生成候选。实施调用效率优化后的最新尝试中，第一轮 Super Agent 和 Discovery 成功，两个真实 POI 搜索成功，第二轮 Super Agent 在 30 秒单次 timeout 处失败。该次总请求约 72.37 秒，工作流为 `planning_failed`，终止原因 `timeout`，没有 Route Agent、步行路线或候选行程。

此前另一次真实尝试成功走到 Discovery 和 Route，但在最终 Critic 前因剩余 deadline 不足而结束。由此可以确认真实 POI、Discovery 筛选和真实步行路线单项路径可用，但完整五次 LLM 规划仍受 Provider 延迟约束。

## 可选模型对照

当前项目配置只提供一个正式模型 `gpt-6.2-sol`。本轮没有发现项目中已配置且明确可用的替代模型，因此没有擅自切换模型或修改 `.env`。没有可用于本报告的合法对照组。

## 自动化验证

- 全量 pytest：164 passed，154.30 秒。
- TypeScript：`npm run check` 通过。
- 前端生产构建：`npm run build` 通过。
- Python：`python -m compileall -q city_quest tests` 通过。
- Alembic：`alembic check` 返回 `No new upgrade operations detected.`

本阶段没有业务代码改动，自动化回归用于确认既有实现未被诊断工作破坏。

## 下一步建议

在当前约束下，下一步需要获得一个可证明的 Provider 延迟条件，例如服务端能将五次请求的典型总等待压到约 70 秒以内并保留波动余量，或由人工批准使用一个已验证、延迟更低且支持同一 structured output 合同的模型。切换模型、调整总时限或改变调用协议都涉及正式配置或产品架构决策，本阶段没有擅自执行。

继续减少调用次数时必须保留 Super Agent 动态决策、Discovery、Route、WorkflowCriticAgent 和 RouteCritic。不能通过跳过 Critic、伪造路线或把 Loop 改成固定流程来制造 90 秒内成功。

本阶段完成后停止。未进入其他功能开发，也未修改旧 Decision Time Machine 项目。
