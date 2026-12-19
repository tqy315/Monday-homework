# DeepSeek 修复后完整真实旅行规划复验报告

复验日期：2026-12-18（Asia/Shanghai）

## 1. 最终结论

**完整成功**。

本次请求通过项目原有 `POST /api/v1/itineraries/ai-plan` 完成了真实 DeepSeek、真实 AMap POI、真实 Route Agent、真实 AMap Walking Route 和 WorkflowCriticAgent 链路。Loop 在 90 秒内成功结束并生成了待用户确认的 candidate 行程。

本次没有接受 candidate，也没有替换活动行程。没有修改业务代码、正式 `.env`、正式数据库或旧项目。

## 2. 测试环境和 Provider 真实性

| 项目 | 结果 |
| --- | --- |
| Git commit | 无 Git 元数据，无法读取 commit |
| LLM Provider | OpenAI-compatible Adapter，实际模型 `deepseek-v4-flash` |
| 服务商域名 | `api.deepseek.com` |
| Adapter | `chat.completions.parse()` |
| Pydantic Structured Output | 使用现有 Agent Schema |
| LLM timeout | 30 秒 |
| LLM max retries | 1，实际调用均 1 次 |
| Loop deadline | 90 秒 |
| 最大迭代 | 8 |
| Places Provider | AMap Web Service，真实 |
| Routing Provider | AMap Walking，真实 |
| API Key | 已配置，未输出 |
| 数据库 | 临时 SQLite，Alembic head |
| 正式数据库 | 未接触 |
| 正式 `.env` | 未修改 |
| Mock 调用 | 0，所有 Provider 记录 `is_mock=false` |

测试进程设置了 `app_env=test` 和临时数据库 URL。正式用户、旅行和行程数据没有被写入。

## 3. 固定用户输入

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

## 4. Discovery 必去地点交接

第 1 轮 Super Agent 选择了一个包含 `must_visit_0` 和一个兴趣主题的 Discovery action。真实 AMap 关键词搜索执行 2 次，均 HTTP 200、`is_mock=false`。

Discovery 结果：

- Provider 返回地点总数：2 个主题合计 20 条，去重后 19 个内部 Place 记录。
- `required_place_ids_found`：1 个内部 Place ID。
- `confirmed_required_place_ids`：同一个 1 个内部 Place ID。
- `selected_place_ids`：5 个内部 Place ID。
- confirmed required ID 位于 selected 集合中。
- selected 集合中的每个 ID 都存在 Provider evidence。
- `is_mock=false`。

真实 Provider 记录显示确认地点为岳麓山本体，Provider 名称为 `amap_web_service`。本次没有把岳麓山索道或其他相关设施作为必去地点强制加入。模型选择的其他 4 个地点属于 Provider 返回的真实候选，且未重复。

## 5. Super Agent → Route Agent 合同

第 2 轮 Super Agent 读取了 Discovery 结果并调度 Route Agent。Route Agent 的执行结果证明输入通过了真实的 `RoutePlanDecisionInput.model_validate()` 和后续确定性业务校验。

合同检查结果：

- 顶层存在 `days`。
- `days` 包含 `2027-05-01` 和 `2027-05-02`，顺序正确。
- 每天包含 `date`、`theme`、`overview`、`stops`、`notes`。
- 每个 stop 包含内部 `place_id`、`arrival_time`、`visit_duration_min` 和 `notes`。
- 总共安排 4 个地点，未重复。
- 所有 `place_id` 都来自 Discovery selected 集合。
- confirmed required 岳麓山 ID 被安排在第 1 天。
- 每日安排 2 个地点，未超过 moderate 节奏上限 4 个。

Route Agent 摘要显示安排了 4 个 selected real places，覆盖 2 天并测量了 2 条 walking route legs。

## 6. 真实 AMap Walking Route 结果

Route Agent 成功调用 `calculate_walking_route` 2 次。两次 Tool 记录均为 `succeeded`、`is_mock=false`、HTTP 200。

| 日期 | Provider 路线距离 | Provider 路线耗时 | Provider |
| --- | ---: | ---: | --- |
| 2027-05-01 | 1,312 米 | 1,050 秒 | `amap_web_service` |
| 2027-05-02 | 2,910 米 | 2,328 秒 | `amap_web_service` |

WorkflowCriticAgent 检查到的路线事实来自 Route Tool 记录。模型没有提供或替代距离、耗时和路线几何。Provider call records 显示两次 walking route 均为单次 attempt、HTTP 200，耗时约 0.939 秒和 0.847 秒。

## 7. WorkflowCriticAgent 和 findings 回灌

本次 Loop 使用成功动作累积后最终审核的路径。WorkflowCriticAgent 实际调用 1 次，耗时约 15.764 秒，输入 4,664 Token，输出 3,500 Token，`is_mock=false`。

Critic 实际检查并接受了：

- 4 个 scheduled IDs 同时存在于 Discovery selected_places 和 provider_places。
- 岳麓山 confirmed required ID 被保留。
- 两天日期覆盖完整。
- 两天没有重复地点。
- 两段 walking route 的 Provider 距离、耗时和非 Mock 状态。
- 搜索和路线 Tool 均成功。

Critic 给出一条非阻断 coverage note，指出 Discovery 本轮搜索了必去主题和自然风光主题，没有单独搜索历史文化主题。该 finding 没有否定当前证据，最终 review 状态为 `accepted`。没有出现需要再次决策的拒绝 findings，因此本次没有展示拒绝后修复路径。

## 8. Loop Trace 和耗时

| 轮次 | Actor | 动作/结果 | LLM 或执行耗时 |
| ---: | --- | --- | ---: |
| 1 | Super Agent | 选择 Discovery，包含必去主题 | 5.713 秒，输入 2,255 / 输出 958 Token |
| 1 | Discovery Agent | 2 次真实 AMap POI 搜索，返回 19 个唯一地点并选择 5 个 | 7.960 秒，输入 3,103 / 输出 1,717 Token |
| 2 | Super Agent | 选择 Route Agent，生成合法两日 `days` 计划 | 4.691 秒，输入 2,785 / 输出 1,036 Token |
| 2 | Route Agent | 2 次真实 walking route Tool 成功 | 1.799 秒确定性和 Tool 执行 |
| 3 | Super Agent | 提议完成当前证据 | 3.611 秒，输入 3,554 / 输出 1,005 Token |
| 3 | WorkflowCriticAgent | 接受完整证据 | 15.764 秒，输入 4,664 / 输出 3,500 Token |

真实 Provider Tool 记录：

- AMap POI：2 次，约 2.849 秒和 1.506 秒。
- AMap Walking Route：2 次，约 0.939 秒和 0.847 秒。
- 所有 Provider records：`is_mock=false`、HTTP 200。

完整 API 请求耗时约 **44.339 秒**，在 90 秒 deadline 内完成。Loop Trace 终止状态为 `succeeded`，终止原因为 `success`。

## 9. 候选行程结果

系统生成了候选版本：

- workflow status：`awaiting_user_confirmation`。
- loop status：`succeeded`。
- candidate status：`candidate`。
- 候选日期：2027-05-01、2027-05-02。
- 候选 stop 数量：4。
- 岳麓山已包含在候选中。
- 地点没有重复。
- 路线段使用真实 Provider 结果。
- 当前活动版本没有被替换。
- 没有自动调用 accept 接口。

这满足候选生成和用户确认边界。测试过程没有接受候选。

## 10. 与上次失败对比

| 项目 | 上次修复前完整规划 | 本次复验 |
| --- | --- | --- |
| Discovery 必去交接 | 必去集合被模糊匹配放大，Route 多次拒绝 | 1 个 confirmed required ID，正确进入 selected 和 Route |
| Route 参数 | 缺少合法 `days` 或遗漏必去地点 | 两天 `days` 通过确定性合同校验 |
| AMap POI | 真实调用成功 | 2 次真实调用成功，19 个去重地点 |
| AMap Walking Route | 未调用 | 2 次真实调用成功 |
| WorkflowCriticAgent | 多轮拒绝/超时，未生成候选 | 1 次最终审查接受 |
| 总耗时 | 约 87 秒 timeout，无候选 | 约 44.339 秒 success |
| 候选版本 | 未生成 | candidate，等待用户确认 |

## 11. 未解决问题和下一步建议

- 本次成功只验证了一个固定旅行需求。还没有验证第二个不同需求，不能据此声称所有城市和约束都稳定成功。
- Critic 提出的“历史文化主题未单独搜索”是非阻断提示。若产品要求每个兴趣都必须有独立 Provider 搜索，需要另行定义规则，本轮没有修改范围。
- 真实 Provider 响应时间仍会波动。本次 44 秒成功不能保证每次都能在 90 秒内完成。
- 测试没有接受 candidate，也没有进入后续用户确认流程。

本轮没有修改业务代码、Prompt、Schema、Agent 架构、正式 `.env`、正式数据库、数据库结构、前端或旧 Decision Time Machine 项目。测试完成后停止。
