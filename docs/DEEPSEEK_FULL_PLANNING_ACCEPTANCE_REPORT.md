# DeepSeek 真实完整 AI 旅行规划验收报告

验收日期：2026-12-18（Asia/Shanghai）

## 最终结论

本次真实完整规划为 **部分成功，完整验收失败**。

DeepSeek 真实调用成功，真实 AMap POI 搜索成功，Super Agent Loop 和 WorkflowCriticAgent 均实际运行。Discovery 返回了真实 Provider 地点并标记 `is_mock=false`。但是 DeepSeek 生成的 Route Agent 参数连续未通过业务合同校验，Route Agent 没有进入真实路线 Tool，最终在 90 秒 deadline 前结束，没有生成候选行程。

因此本次不能宣称真实完整端到端成功，也不能建议直接把 DeepSeek 作为已验收的正式模型。失败根因主要是模型输出与当前 Route Agent 业务参数合同及必去地点约束不一致，随后多轮 Critic/决策消耗了剩余时间。

## 实际配置与隔离

| 项目 | 实际结果 |
| --- | --- |
| LLM Provider | `openai` Adapter |
| 实际模型 | `deepseek-v4-flash` |
| 服务商域名 | `api.deepseek.com` |
| Adapter 调用 | `chat.completions.parse()` |
| Structured Output | Pydantic response model |
| Loop 最大迭代 | 8 |
| 本次 Loop 总 deadline | 90 秒 |
| LLM 单次 timeout | 30 秒 |
| Places Provider | AMap，真实 |
| Routing Provider | AMap，真实配置，但本次未执行路线请求 |
| API Key | 已配置，未输出 |
| 数据库 | 临时 SQLite，Alembic head |
| 正式数据库 | 未接触 |
| 正式 `.env` | 未修改 |
| 正式业务数据 | 未产生 |

测试使用独立 Python 进程、临时数据库文件和 `app_env=test`。请求仍通过项目原有 `POST /api/v1/itineraries/ai-plan`，没有手动拼装候选行程。

## 用户完整输入

```json
{
  "destination": "长沙",
  "start_date": "2027-05-01",
  "end_date": "2027-05-02",
  "travelers": 2,
  "interests": ["自然风光", "历史文化"],
  "pace": "moderate",
  "travel_preference": "walking",
  "must_visit": ["岳麓山"],
  "excluded_types": [],
  "special_requirements": "每日安排合理，不要重复景点"
}
```

## Route Agent 实际参数合同

代码中的 `RoutePlanDecisionInput` 定义为：

```python
class RoutePlanDecisionInput(BaseModel):
    days: list[PlannedDayInput] = Field(min_length=1, max_length=14)
```

每个 `PlannedDayInput` 必须包含 `date`、`theme`、`overview`、`stops` 和 `notes`。每个 stop 使用 `place_id`、`arrival_time`、`visit_duration_min` 和 `notes`。工作流随后还确定性检查：

- 日期必须完整覆盖 2027-05-01 和 2027-05-02。
- 地点 ID 必须是 Discovery selected 的内部 Place ID。
- 必须包含所有验证过的必去地点。
- 地点不能重复。
- 每日数量不能超过节奏上限。
- 路线距离、时长和几何只能来自真实路线 Tool。

Super Agent Prompt 明确要求使用 `{"days": [...]}`，并要求只使用 Discovery selected 的内部 Place ID。本次实际运行证明，Prompt 和顶层 `SuperAgentDecision` Schema 没有保证模型每次都遵守这个嵌套业务合同。

## Agent Loop Trace

### 第 1 轮

1. Super Agent 成功，耗时约 3.44 秒。
2. Discovery Agent 成功，耗时约 11.17 秒。
3. 两次真实 AMap POI 搜索成功，工具耗时约 0.49 秒和 0.50 秒。
4. Discovery 得到 19 个唯一 Provider 地点，选择 5 个，`is_mock=false`。
5. Discovery 的 `required_place_ids_found` 包含 10 个匹配到必去主题的内部 ID，但 selected IDs 只包含其中部分。
6. 因规划设置成功动作延后 Critic，没有在本轮 Discovery 后立即调用 WorkflowCriticAgent。

### 第 2 轮

1. Super Agent 成功，耗时约 14.98 秒。
2. 生成了 Route Agent 调用，但参数中的地点集合没有包含全部已验证的必去地点。
3. Route Agent 在确定性校验阶段拒绝，错误为 `Route Agent must include every verified must-visit place.`
4. 没有调用 AMap Walking Route Tool。
5. WorkflowCriticAgent 成功，耗时约 8.09 秒。
6. Critic findings 返回下一轮 Super Agent，指出 Discovery/Route 证据和必去地点约束问题。

### 第 3 轮

1. Super Agent 成功，耗时约 5.65 秒。
2. 再次生成 Route Agent 调用，但 `days` 结构不符合 Route Agent 的 Pydantic 输入合同。
3. Route Agent 在参数验证阶段拒绝，错误为 `Route Agent arguments must contain a valid dated days plan using selected Place IDs.`
4. 没有调用路线 Provider。
5. WorkflowCriticAgent 成功，耗时约 11.50 秒。
6. Critic findings 再次反馈到下一轮决策。

### 第 4 轮

1. Super Agent 成功，耗时约 1.30 秒。
2. Discovery Agent 再次成功，耗时约 16.10 秒。
3. 第三个真实 AMap POI 搜索成功，耗时约 0.51 秒。
4. 这次 Discovery 返回 10 个新 Provider 地点并选择 6 个，仍未形成可被 Route Agent 使用的完整必去地点集合。

### 第 5 轮

1. Super Agent 成功，耗时约 12.80 秒。
2. 再次生成 Route Agent 调用，仍未包含全部已验证的必去地点。
3. Route Agent 确定性拒绝，错误仍为 `Route Agent must include every verified must-visit place.`
4. 剩余时间不足以按最近 Critic 时长安全启动新的审核。
5. Loop 结束，终止原因为 `timeout`。

Critic findings 确实影响了后续 Super Agent 决策。后续决策从重复路线尝试转向再次 Discovery，但没有在剩余时间内生成满足合同的 Route 计划。

## Provider 和 Tool 证据

| 能力 | 结果 |
| --- | --- |
| DeepSeek Super Agent structured request | 多次成功，`is_mock=false` |
| DeepSeek Discovery structured request | 多次成功，`is_mock=false` |
| DeepSeek WorkflowCritic structured request | 两次成功，`is_mock=false` |
| AMap keyword POI search | 3 次成功，HTTP 200，`is_mock=false` |
| AMap walking route | 本次 0 次，Route Agent 参数校验在路线 Tool 之前失败 |
| Route Tool 调用记录 | 0 |
| 候选行程 | 未生成 |

本次没有把 AMap POI 结果伪装成路线结果，也没有用直线距离、Mock 路线或静态地点补造候选。

## LLM 调用诊断

以下为 Adapter 记录的主要真实调用数据。HTTP hook 数值是 SDK 请求钩子测量值，不能单独视为供应商端完整排队时间。

| Agent | 次数 | 总耗时范围 | 输入 Token 范围 | 输出 Token 范围 | 重试 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Super Agent | 5 | 1.30–14.98 秒 | 2,155–4,360 | 220–3,498 | 0 |
| Discovery Agent | 2 | 11.17–16.10 秒 | 1,890–3,071 | 2,387–3,537 | 0 |
| WorkflowCriticAgent | 2 | 8.09–11.50 秒 | 3,135–3,245 | 1,847–2,648 | 0 |

首次 Super Agent、Discovery 和后续 Critic 均为真实结构化响应。Adapter 记录的本地 Agent preparation 通常为数毫秒，较大的差值包含 SDK 结构化响应处理和 Provider Adapter 处理时间。没有出现认证错误、结构化解析错误或 30 秒单次 timeout。总请求耗时约 87.071 秒。

## 最终状态

| 验收项 | 结果 |
| --- | --- |
| 用户需求解析 | 部分成功，需求进入 planning context |
| 真实 POI 搜索 | 通过 |
| 必去地点岳麓山 | Provider evidence 中有匹配记录，但没有稳定进入 selected/Route 计划 |
| Super Agent 动态决策 | 通过，执行了 5 次决策 |
| Route Agent 合法 `days` 参数 | 失败 |
| Route Agent 两天计划 | 未生成 |
| 真实 AMap 路线 | 未调用 |
| Critic 审核 | 部分通过，完成两次审查并反馈 findings |
| 候选日期覆盖 | 未验证 |
| candidate 行程版本 | 未生成 |
| 自动接受活动行程 | 未发生 |
| 90 秒 deadline | 未在成功状态内完成，约 87.071 秒后以 timeout 结束 |

## 失败根因判断

当前主要根因是模型输出与业务约束的交接问题：

1. Discovery 把多个匹配到必去文本的 Provider 地点写入 `required_place_ids_found`，但模型选择的 selected IDs 没有覆盖全部已验证必去 ID。
2. Super Agent 顶层 `SuperAgentDecision` 通过，但 Route Agent 参数在业务层缺少必去地点或不满足 `days` 嵌套结构。
3. Critic 能发现并反馈问题，但每轮真实 LLM 决策仍消耗秒级时间，剩余 deadline 不足以完成修正、路线和最终审核。

这不是 AMap POI 认证失败，也不是 Route Provider 返回错误。Route Provider 在本次甚至没有被调用。当前不应通过删除 Route 校验、自动补入未选地点或固定 Route 参数来掩盖问题。

## 是否建议正式切换 DeepSeek

暂不建议以“完整规划已验收”的名义正式切换。DeepSeek 的结构化调用速度和 Schema 兼容性已通过单项测试，但完整真实规划失败，且暴露出 Super Agent 参数合同和必去地点选择质量问题。

可以继续把 DeepSeek 保留为隔离完整规划测试候选。正式切换前至少需要解决或验证以下事项：

- Super Agent 稳定生成当前 `{"days": [...]}` Route Agent 参数。
- Route 计划包含全部验证过的必去地点。
- Route Agent 成功调用真实 AMap walking Tool。
- 最终 WorkflowCritic 接受完整证据。
- 生成覆盖两天且等待用户确认的 candidate。

本轮没有修改 Python、TypeScript、正式 `.env`、正式数据库、数据库结构、Agent 架构、Loop deadline、单次 timeout、前端或旧 Decision Time Machine 项目。
