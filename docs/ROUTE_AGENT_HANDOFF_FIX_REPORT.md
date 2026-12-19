# Route Agent 地点交接与规划上下文修复报告

## 根因

规划流程一直在每个 Discovery 结果中保留两类数据：Places Provider 返回并持久化的全部地点，以及 Discovery Agent 明确选择的地点 ID。Route handler 正确拒绝未选择的地点，但 Loop 之前把全量 Provider 列表放在通用 `places` 字段中，且 Super Agent Prompt 没有清楚区分候选证据和已选集合。真实 trace 中 Route 决策传入了 Provider 证据集合中的 Place ID，该 ID 不在 Discovery 的 selected IDs 中，于是 Route handler 的来源校验在路线 Provider 调用前拒绝了整个计划。

ID 的 canonical 形式在正常路径上都是内部 `Place.id`。POI 的 `provider_place_id` 另存作外部来源映射，没有发现 UUID、字符串类型或转换错误。修复后，Route 决策只读取 Discovery 的 `selected_places`，Route 校验同时要求每个 ID 存在于内部 Provider Place 字典并在累计 Discovery selected ID 集合中。

`WorkflowCriticAgent` 原先拿到执行结果和自然语言 `critic_guidance`，但没有独立结构化的原始请求/允许 topic 列表。它会把每步结果当作最终结果审查，因此首次 Discovery 后可能要求 Route 结果。Loop 仍会把实际执行结果作为增量 observation 返回 Super Agent，但 Critic 缺少可靠的结构化约束来源。

浏览器 trace 只记录了地点数量和错误文本，没有记录 10 个地点与 9 个 selected ID 的逐项清单，因此无法从该次历史 trace 还原具体真实 ID 映射。自动化 10/9 用例使用显式标记的 Mock Provider 和 Mock LLM，报告中的真实验证单独列出。

## 修改

- `city_quest/agents/trip_planning.py` 将 Discovery 输出拆成 `provider_places` 和 `selected_places`，并返回 canonical `selected_place_ids`。发现选择若无法映射到内部 Provider Place 时显式失败。
- 同一文件更新 Super Agent 指令，明确只能把 Discovery 的 `selected_places` 内部 `place_id` 交给 Route Agent。Provider ID 和只有搜索证据的 ID 不可作为行程点。Route 参数 Schema 错误及地点来源错误现在以 `invalid_agent_arguments` 拒绝，错误发生在调用路线服务之前。
- 同一文件新增 `_validate_route_place_ids()`，分别检查内部 Provider evidence 和 Discovery selection，保留地点来源不变量。
- `city_quest/agents/orchestrator.py` 给 Super Agent 的 Discovery Loop observation 使用瘦身格式，只保留 10 个 Provider 总数、未选数量和明确选中地点的内部 ID/名称/类别，避免把未选择地点的完整搜索结果混作路线候选。Loop 原始执行记录仍分别保留 provider evidence 和 selected set。
- 同一文件给 Route Agent 结果保留选中内部 ID 和路线事实供后续 Loop 决策。参数拒绝时记录安全的已提交 `route_place_ids_received`，用于确认实际 Route 输入。
- `city_quest/agents/implementations.py` 扩展 Critic 输入，加入结构化 `planning_context`。
- `city_quest/agents/orchestrator.py` 每轮 Critic 请求都传递原始结构化旅行请求、允许搜索 topic、节奏、每日 stop cap、交通模式及其他约束。Critic guidance 明确区分中间 Discovery 证据和最终计划审核。
- `city_quest/core/logging.py` 允许写入安全的 Route Place ID 诊断字段，不记录请求密钥或认证头。
- `tests/integration/test_ai_trip_planning.py` 增加 10 个 Provider 地点、9 个选择、未选地点拒绝、错误 ID、Critic 原始上下文和非法 topic 不调用 POI Tool 的测试。

没有更改数据库 schema 或 Migration。保留 Super Agent、真实决策 Loop、最大 8 轮、Route/Discovery/Critic、候选确认和固定 90 秒总时限。

## 自动化验证

- 定向测试 `uv run pytest -q tests/integration/test_ai_trip_planning.py tests/unit/test_agent_workflow.py tests/integration/test_itinerary_revisions.py`：28 passed。
- 全量 `uv run pytest -q`：162 passed，0 failed，206.66 秒。
- Python `compileall`：通过。
- TypeScript `npm run check`：通过。
- 前端 `npm run build`：通过。
- `uv run alembic check`：通过，`No new upgrade operations detected.`。

定向 Mock 测试明确标记为 `is_mock=true`，不代表地图线上结果。

## 真实 Provider 验证

使用当前本地配置的 OpenAI-compatible `gpt-6.2-sol` 和高德 Web Service。请求均少量执行，未输出或记录密钥。

### Discovery 与路线段单项

- 高德 POI `/v3/place/text`：HTTP 200，返回 10 条 Provider 记录，`is_mock=false`。持久化后有 10 个具坐标的内部 Place 候选。
- Discovery Agent：真实结构化 LLM 调用成功，返回 2 个所给候选的内部 `place_id`，均能匹配内部 Provider Place 记录，`is_mock=false`。
- Route Agent：收到上述 2 个选中内部 ID，并经现有 Route Tool 发起一次真实高德步行路线请求。
- 高德步行路线：HTTP 200，`provider_name=amap_web_service`，返回 4,651 米、3,721 秒、136 个几何点，`is_mock=false`。Registry 中 `search_travel_places` 与 `calculate_walking_route` 均为 `succeeded`。

这验证了真实 Discovery selected ID 到 Route Agent 再到路线 Provider 的交接。

### 完整真实 AI 规划

使用单日、轻松节奏、步行偏好的真实 `/api/v1/itineraries/ai-plan` 请求，数据库位于临时隔离文件。

- Super Agent 首轮成功，耗时约 43.56 秒。
- POI Tool 成功，返回 10 条真实地点。
- Discovery Agent 成功，耗时约 17.83 秒，选择 9 条真实地点。
- 首轮 WorkflowCriticAgent 成功，耗时约 20.33 秒。
- 第二轮 Super Agent 在约 8.27 秒时被剩余 deadline 截止。
- 总请求约 90.10 秒，以 `timeout` 结束。没有 Route Agent invocation、路线 Tool 调用或候选行程。

因此完整真实规划仍未通过，当前阻塞是现有 90 秒 Loop deadline 与真实多次 LLM 调用耗时，不是地点 ID 交接。按本阶段限制没有修改超时。

## 尚未解决

- 完整真实规划在固定 90 秒 deadline 内未能完成第二轮决策。
- 用户提供的先前浏览器 trace 没有逐项 ID，无法事后还原其中真实 10/9 清单。修复后的 trace 会明确拆分 Provider 数量、selected IDs 和 Route 实际接收的 Place IDs。
- 当前 8000 端口浏览器服务可能仍运行旧启动进程。要让浏览器使用本次代码，需要重启该后端。
- 未修改前端、预算流程、地图发现、移动 Demo、数据库结构或旧项目。
