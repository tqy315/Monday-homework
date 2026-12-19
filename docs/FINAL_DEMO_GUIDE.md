# CITY QUEST 最终现场演示指南

## 1. 演示前启动

在项目根目录执行：

```powershell
./start-city-quest.ps1
```

不自动打开浏览器时执行：

```powershell
./start-city-quest.ps1 -SkipBrowser
```

启动脚本会执行迁移、启动后端 `http://127.0.0.1:8000` 和前端 `http://127.0.0.1:5173`，并检查服务就绪。

演示前确认：

- 根目录 `.env` 中 LLM、AMap Web Service Provider 已配置。
- `frontend/.env` 中 AMap JS Key 和安全密钥已配置。
- 不在屏幕、录屏或讲解中展示 API Key。
- `GET /health/ready` 返回 ready。

## 2. AI 旅行规划演示

打开“行程”页面，使用固定示例：

- 目的地：长沙
- 日期：2027-05-01 至 2027-05-02
- 人数：2
- 兴趣：自然风光、历史文化
- 节奏：适中
- 交通：步行
- 必去：岳麓山
- 特殊要求：每日安排合理，不要重复景点

点击生成候选。讲解请求进入 `POST /api/v1/itineraries/ai-plan`，Super Agent 每轮选择一个下一步，Discovery 使用真实 POI evidence，Route Agent 使用真实路线 Tool，WorkflowCriticAgent 审核最终证据。页面展示的路线距离和耗时必须来自 AMap Provider。

现场可以打开 Agent 页面展示 Loop Trace、Agent invocation、Tool invocation、Critic findings 和终止原因。当前 DeepSeek 完整规划曾在隔离环境生成过 candidate，但 Provider 响应有波动。若本次规划失败，展示失败阶段和真实错误，不把 Mock 流程称为真实成功。

## 3. 候选确认

候选行程显示完整日期、地点和路线事实。先说明候选状态为 `candidate`，活动版本仍保持原状态。点击“接受”后活动版本才切换。若演示拒绝，使用临时隔离行程，确认拒绝后原活动版本保持不变。

候选未确认前不会自动替换活动行程。

## 4. Explore 地图探索

从候选卡点击“进入地图探索”，或打开 Explore 页面。

### 地图和附近发现

说明地图通过 AMap JS SDK 初始化。正常浏览时附近发现集合经过前端去重、距离/数据质量排序，最多显示 5 个。地图 Marker 和附近列表使用同一集合。

### 点击地图传送

在地图空白区域点击一次：

1. 没有探索会话时，创建 Teacher Demo 会话。
2. 再点击两次，调用已有 `/api/v1/explorations/{id}/demo/teleport`。
3. 观察人物位置、Demo 来源提示、附近发现和地图视角更新。
4. 说明后端写入 TrailPoint 并标记 discontinuity，位置不会伪装成 GPS。

点击地点 Marker 时只打开地点详情。路线、轨迹和地图控件不会触发传送。

Normal 会话使用浏览器 Geolocation。Normal 状态下点击地图会提示不会修改真实定位。

### 搜索隔离

搜索“岳麓山”：

- 地图和列表只显示搜索结果。
- 点击搜索 Marker 打开地点选择详情。
- 搜索状态下再次点击地图传送，搜索结果仍保留。
- 清空搜索后恢复最多 5 个附近地点。

## 5. 轨迹、到达和详情

需要展示 TrailPoint、回放、暂停/恢复、重置、服务端清空或手动 Demo 到达时，从 Explore 的“轨迹与到达详情”进入 Movement 页面。说明该页面保留底层管理能力，不是完成地图演示的必经入口。

- Demo 传送来源为 Demo，并标记 Mock/discontinuity。
- Normal GPS 来源为客户端报告位置，并保留 GPS 事实边界。
- Trail 清空只删除当前探索会话的 TrailPoint。
- ArrivalEvent 具备幂等规则。
- 到达后路线更新是待确认 candidate，不自动改变活动行程。

## 6. AI 景点解释

点击地点详情查看当前页面提供的景点信息。当前项目没有 Guide/知识检索 REST API，页面不会伪造 AI 讲解。若演示环境接入了后续独立讲解服务，必须明确标注其真实 Provider 和数据来源。

## 7. 向老师解释核心技术

- **Super Agent**：每轮请求一个结构化下一步决策，选择 Discovery、Route、Tool、finish 或 fail。它不是固定顺序脚本。
- **Discovery Agent**：只筛选 Provider 返回的地点 ID，不能生成不存在的 POI。
- **Route Agent**：使用已选内部 Place ID，路线距离、耗时和几何由 AMap Tool 提供。
- **WorkflowCriticAgent**：检查来源、日期、必去地点、路线证据和执行记录，并把 findings 反馈给下一轮。
- **RouteCritic**：确定性检查路线、地点顺序、保护状态和行程不变量。
- **Tool Registry**：统一参数 Schema、权限、超时、调用记录和 Mock provenance。
- **Provider Adapter**：隔离 DeepSeek/OpenAI-compatible、AMap POI 和 AMap Walking 的接口与错误。
- **MCP**：当前使用官方 SDK 的 stdio Client/Server 实现，应用默认关闭 MCP。Standalone Server 当前提供 Provider readiness，不是产品默认搜索工具。
- **Skills**：带 frontmatter 的 Markdown 约束文本，由 `SkillsLoader` 读取并注入 Agent。

## 8. 失败备用方案

如果真实 LLM 因 Provider timeout 或结构化响应错误失败：

1. 保留失败页面和 Trace，说明真实失败阶段。
2. 展示此前 `docs/DEEPSEEK_FULL_PLANNING_RETEST_REPORT.md` 的真实成功证据，但说明它是历史隔离验收记录。
3. 使用 `pytest` 的显式 Mock 流程展示可复现的 Agent Loop、Critic feedback 和候选确认，但明确标记 `is_mock=true`。
4. 继续演示地图、点击传送、搜索隔离和轨迹功能，它们不依赖本次 AI 请求是否成功。

## 9. 主动说明的限制

- 实体 GPS 没有在真实手机硬件上验证。
- Guide/知识检索未接入产品 API。
- 景点照片没有可靠 Provider，使用占位。
- 公交、驾车和混合交通没有真实路线 Provider。
- DeepSeek 结构化响应和完整规划耗时存在 Provider 波动。
- 当前目录没有 Git 元数据，无法提供 commit 或仓库级 diff。

演示完成后停止，不进入下一阶段。
