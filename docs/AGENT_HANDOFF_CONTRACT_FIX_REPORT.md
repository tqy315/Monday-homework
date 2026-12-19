# Agent Hand-off Contract 修复报告

完成日期：2026-12-18（Asia/Shanghai）

## 结论

本轮修复了 Discovery 必去地点交接和 Route Agent 参数合同反馈问题，并完成真实单项验证。真实 DeepSeek Discovery 能区分“岳麓山”本体与“岳麓山索道”，真实 Super Agent 输出的 Route 参数通过 `RoutePlanDecisionInput` 校验。

本轮没有再次执行完整旅行规划，因此不能宣称 candidate 或真实 AMap Walking Route 端到端成功。完整规划仍需下一轮单独验收。

## 真实根因

### 顶层 Schema 通过但 Route 合同失败

`SuperAgentDecision.arguments` 的类型是开放的 `dict[str, Any]`。它只能校验动作、Agent 名称和字段互斥关系，不能表达不同 child Agent 的嵌套参数合同。因此模型可以返回一个顶层合法的 `call_agent`，但 `arguments` 仍缺少 `days`、日期、stop 字段，或使用了不符合 Route Agent 的其他结构。

Route Agent 自己通过 `RoutePlanDecisionInput.model_validate(arguments)` 做第二层确定性校验。修复前这个边界错误只返回了笼统的“valid dated days plan”消息，下一轮模型难以精确修正。

### 必去地点集合被子串匹配放大

原实现 `_matches_required()` 在地点名称或地址中做简单大小写子串匹配。对“岳麓山”会把本体、索道、停车场等所有包含关键词的 Provider 记录加入 `required_place_ids`。Route Agent 随后被要求安排整个集合，导致一条用户必去要求被错误扩展为多个必须安排的地点。

`required_place_ids_found` 原先因此混合了“关键词匹配记录”和“已确认的必去地点”。这两个概念现在分开处理。

## 修复内容

### 必去地点解析

`city_quest/agents/trip_planning.py` 现在使用确定性名称匹配和消歧规则：

- 规范化地点名称和用户必去名称。
- 完全相同的地点名称优先级最高。
- 仅接受有限的地点本体后缀，例如“景区”“风景区”“风景名胜区”“国家公园”“自然保护区”。
- 地址包含关键词不会单独确认必去地点。
- “岳麓山索道”等相关设施不会被认定为“岳麓山”本体。
- 同一优先级存在多个候选时标记为 unresolved，不伪造唯一确认结果。
- 找不到唯一 Provider 证据时返回明确业务错误，不能继续生成不完整计划。

解析结果中的 `required_place_ids_found` 现在只包含已确认的内部 Place ID，并新增 `confirmed_required_place_ids` 作为明确字段。

Discovery Agent 返回后，系统会将已确认的必去内部 Place ID 确定性补入 `selected_place_ids`。这一步不会添加 Provider 未确认的地点，也不会把未选的普通 POI 自动加入 Route。

### Route 参数合同

Super Agent 的规划上下文现在提供完整 Route 合同示例，包括：

- 顶层 `days`。
- 每天的 `date`、`theme`、`overview`、`stops`、`notes`。
- 每个 stop 的 `place_id`、`arrival_time`、`visit_duration_min`、`notes`。
- 每个旅行日期必须出现且顺序一致。
- `place_id` 必须是 Discovery selected 的内部 ID。
- 必须包含所有 confirmed required IDs。

Route 参数校验失败时，现在返回具体信息：

- Pydantic 字段路径和缺失字段。
- 期望日期与收到日期。
- 未选内部 ID或 Provider ID 的具体集合。
- 缺少的 confirmed required IDs 和完整确认集合。

这些错误仍作为 Loop execution evidence 进入后续 Super Agent 和 Critic context。没有删除 Critic，也没有把动态 Loop 改为固定顺序。

## 修改文件

| 文件 | 修改内容 |
| --- | --- |
| `city_quest/agents/trip_planning.py` | 必去地点名称匹配、唯一消歧、confirmed required ID 交接、selected ID 确定性补入、Route 合同示例和具体错误反馈 |
| `tests/integration/test_ai_trip_planning.py` | 新增本体/相关设施匹配、唯一确认、歧义 unresolved 和 required ID 补入测试 |
| `docs/AGENT_HANDOFF_CONTRACT_FIX_REPORT.md` | 本报告 |

没有修改数据库模型或 Migration，没有修改前端、Provider 配置、Loop deadline、单次 timeout、预算功能或旧项目。

## 自动化验证

- 定向 Agent/旅行规划测试：25 passed。
- 全量 pytest：167 passed，152.73 秒。
- Python compileall：通过。
- TypeScript：`npm run check` 通过。
- 前端生产构建：`npm run build` 通过。
- Alembic：`No new upgrade operations detected.`

全量测试比修复前增加了 3 个聚焦测试，覆盖本次真实失败原因，没有删除或跳过原有测试。

## DeepSeek 真实单项验证

### Discovery hand-off

使用真实 `deepseek-v4-flash` 和当前 Pydantic `DiscoveryAgentOutput`，输入固定脱敏 Provider 候选：

- `must-mountain`：岳麓山。
- `cable-facility`：岳麓山索道。
- `museum`：湖南省博物馆。

真实结果：

- 请求成功，约 1.959 秒。
- `is_mock=false`。
- selected IDs 为 `must-mountain` 和 `museum`。
- 选择了必去地点本体。
- 没有选择索道设施。
- 所有 selected IDs 均存在于 Provider evidence。

### Super Agent Route contract

使用真实 `deepseek-v4-flash` 和当前 `SuperAgentDecision`，上下文明确提供两个 selected 内部 ID、confirmed required ID 和完整 Route 合同。

真实结果：

- 请求成功，约 2.575 秒。
- `is_mock=false`。
- 动作为 `call_agent`，目标为 `route_agent`。
- `arguments` 通过真实 `RoutePlanDecisionInput.model_validate()`。
- 日期覆盖 `2027-05-01` 和 `2027-05-02`。
- Route place IDs 为 `must-mountain` 和 `museum`，均属于 selected 集合。

这两次是单项交接验证，不包含真实 AMap Walking Route Tool，也不生成候选行程。

## 架构和职责保留情况

- Super Agent 仍每轮动态请求模型决策。
- Discovery Agent 仍使用真实 Provider evidence 和结构化筛选。
- Route Agent 仍负责日期、地点和路线输入确定性校验。
- WorkflowCriticAgent 仍执行独立证据审查。
- Critic findings 仍回灌下一轮 Super Agent。
- Route Tool 仍是真实距离、耗时和几何的唯一来源。
- 8 轮最大迭代和 90 秒总 deadline 保持不变。
- 候选仍需审核成功并等待用户确认，不能自动替换活动行程。

## 尚未解决的问题

- 尚未重新运行完整 DeepSeek 旅行规划，因此还没有确认真实 AMap Walking Route Tool 能否在修复后的 Route 参数下执行。
- 尚未确认最终 Critic 能否在完整规划中接受两天候选并生成 candidate。
- Provider 返回多个同优先级本体候选时，当前规则会明确阻断并报告 unresolved，需要用户或更高质量 Provider 证据消歧。
- 本轮没有修改模型 Prompt 之外的 Agent 架构，也没有保证所有真实模型在复杂长上下文下都稳定生成 Route 合同。

本轮没有修改正式数据库、正式 `.env` 或旧 Decision Time Machine 项目，也没有将单项成功描述为完整旅行规划成功。
