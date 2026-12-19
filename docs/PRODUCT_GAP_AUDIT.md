# CITY QUEST 最新产品定义差距审计

审计依据是任务书中“AI 智能旅行规划与动态探索系统”的最新产品定义，以及当前 CITY QUEST 实际代码。旧 Decision Time Machine 不作为功能证据。本文是只读分析，未修改代码。

审计基线：Phase 3 实施前。AI 自动初始规划和多日候选版本已在 Phase 3 实施。当前实现和未完成项见 `docs/PHASE_3_REPORT.md`。

状态含义：**已实现**代表存在当前 API/UI/Service 可运行路径；**部分实现**代表仅覆盖所需流程的一部分；**未实现**代表当前没有对应业务逻辑；**无法确认**代表没有足够运行/数据证据。

## 功能核对

| 功能 | 状态 | 实际代码证据及差距 |
| --- | --- | --- |
| 旅行需求输入 | 部分实现 | `InitialItineraryInput`（`city_quest/domain/itinerary.py:191-200`）支持 owner、city、标题、用户已选 Place IDs、步行模式、可选分钟预算和起点。没有日期、旅行天数、兴趣、节奏、交通偏好或特殊要求。前端 `ItineraryPage` 要求勾选已存在地点。 |
| AI 自动规划 | 未实现 | `POST /api/v1/itineraries`（`city_quest/api/itineraries.py:40-55`）调用 `ItinerarySuperAgent.create_initial()`，但输入要求 `selected_place_ids`，`RouteAgent.plan_initial()` 将这组 ID 交给确定性 `RoutePlanningService`（`city_quest/agents/routes.py:80-93,212-232`）。它不从自然语言需求主动搜索并筛选初始景点，也不调用 OpenAI Provider。 |
| 地点发现 | 已实现 | `POST /api/v1/places/search` 接现有 Places Provider；F2 位置更新后调用 `DiscoveryService.discover()` 并持久化发现结果（`city_quest/services/exploration_tracking.py:153-188`）。2026-12-16 真实 Provider 报告记录了 AMap 返回 `is_mock=false` 的 POI。 |
| 每日行程 | 未实现 | `Trip`/`ItineraryVersion`/`ItineraryStop` 是无日期的有序单行程快照（`city_quest/db/models/itinerary.py:26,61,100`）。没有日程日期、日序、每天行程分组或每日住宿/活动模型。 |
| 真实路线 | 已实现 | E2 `AmapWalkingRoutingProvider` 返回 Provider 距离、耗时、steps 和 GCJ-02 几何；E3 通过 Tool Registry 调用。真实验收报告记录了一次非 Mock 路线、73 个几何点。无 Provider 时创建要求路线的初始行程会失败，不造路线。 |
| 预算估算 | 未实现 | `time_budget_min` 是可选时间上限，不是金钱预算。模型无景点票价、交通费、餐饮费或费用来源状态。代码搜索未发现旅行成本汇总实现。 |
| 预算控制 | 未实现 | 没有总预算金额、费用分项、超预算确定性校验或自动调整逻辑。路线 Critic 只检查路线覆盖和路线几何/Provider 事实。 |
| 对话修改 | 未实现 | 当前没有旅行规划对话 API。`GuidePage` 明确不发送问题，E3 候选入口是用户点击某地点后的结构化 REST 请求。 |
| 手动修改地点和顺序 | 部分实现 | 用户可以勾选初始地点、从候选列表明确加入一个地点并接受/拒绝候选。前端没有拖放或顺序编辑，API 也没有 reorder/remove/replace proposal endpoint。Service 的 lock/progress 操作存在，但当前 Router 没有公开所有这些修改入口。 |
| 候选版本管理 | 已实现 | E1/E3 有不可变 ItineraryVersion、revision、保护约束、候选、接受、拒绝、undo Service；REST 暴露创建、加入地点候选、当前/历史读取和接受/拒绝。新地点候选接受前不切换活动版本。 |
| 动态探索 | 已实现 | Normal/Demo 更新共用位置/Trail/Discovery 服务，使用既有半径、阈值、冷却及去重，并保留 provenance。 |
| 用户确认新地点加入 | 已实现 | 发现记录默认为 discovered。`ItinerarySuperAgent.propose_addition()` 通过选择记录和候选版本；REST 明确加入后生成 candidate，需要单独 accept。未选发现不会自动进入行程。 |
| GPS | 部分实现 | 前端通过 Geolocation 获取位置并发给 Normal API，后端校验范围、新鲜度、accuracy 和 revision。服务端无法证明硬件真实性，F1/F3 报告也没有真实设备验证。 |
| Demo | 已实现 | Teacher Demo 使用后端确定性移动、revision、pause/resume/reset/teleport、轨迹 discontinuity 和手动到达，位置标记 `is_mock=true`。 |
| 到达检测 | 已实现 | `ArrivalService` 使用坐标转换、Geodesic 和 Place fence，幂等 ArrivalEvent 与 itinerary stop 更新在事务中处理。手动 Demo arrival 有独立 source。 |
| 动态重规划 | 部分实现 | E3 支持用户后来选择地点后的剩余顺序插入，以及 F3 到达后的剩余路线更新候选。已完成/锁定/用户选点受保护。它不基于自然语言重排每日行程，也不做预算或多日优化。 |
| 轨迹管理 | 部分实现 | F2 有分页查询、来源和 discontinuity。前端“清空显示”只对本地 `visibleTrail` 调用 `setVisibleTrail([])`（`frontend/src/pages/MovementPage.tsx:377-386`）；无 delete API/Repository 方法，重新 refresh 会读回服务端历史。 |
| Workflow 恢复 | 部分实现 | 刷新后从后端 Itinerary history 重新找到 candidate（`frontend/src/App.tsx:101-119`），但最近的 `workflow` state 初始为 null（`:68-69`），不写 localStorage。Agent 调用记录和结果摘要刷新后丢失；不会重新执行工作流。 |
| 真实照片 | 未实现 | `PlaceRecord` 只有地点来源 `source_url`，没有 photo URL、摄影者、授权或版权字段（`city_quest/domain/places.py:87-108`）。详情页直接显示“没有可验证的地点图片”（`frontend/src/pages/PlacePage.tsx:97-105`）。 |
| Agent 可视化 | 部分实现 | Tool 调用列表取自 E3 response；但 `AgentsPage.tsx:9-27` 对所有 Agent 状态都设置“已完成”，`:79-95` 用固定步骤展示 Super Agent/Route Agent/Critic。E3 实际使用 `ItinerarySuperAgent`、确定性 Route Agent 和同步 `RouteCritic`，并不返回上述通用 Agent invocation 列表。 |

## 最新产品方向与既有 E1-E3 的关系

E1-E3 的版本管理对用户确认、保护约束、并发修改和历史回滚是可复用的实现基础。建议保留它作为所有候选修改的唯一写入边界。当前缺口在于规划输入和候选内容生产：没有让 Agent 基于日期、兴趣、节奏与预算主动发现并组织每日 Stop 的服务，也没有对话解析和手动顺序调整 API。

POI 搜索和路线服务已有真实 AMap Adapter，并在此前 Provider 验收中分别做过少量真实调用。它们提供“查地点”和“算两点步行路线”的能力，不等同于初始旅行意图规划或完整每日路线组织。旅行费用应来自真实、估算、未知的显式数据合同，使用普通确定性代码聚合与检查；没有来源时不应把 LLM 输出解释为价格事实。

## 建议的产品实施顺序

1. 定义覆盖目的地、日期/天数、预算、兴趣、节奏和交通偏好的结构化旅行请求，以及费用来源/可信度合同。
2. 在现有 Place Provider 与版本系统上实现“主动搜索 -> 过滤 -> 多日候选”的有界 Super Agent Loop；每次工具/子 Agent 返回后更新状态、再决策，并将 Critic findings 输入下一轮，有限迭代后提交候选。
3. 由确定性费用服务汇总真实/估算金额并保留未知金额，检查预算上限；Critic 同时审查预算与行程时间约束。
4. 将自然语言修改解析和手动地点/顺序变更统一转成 E1 `VersionProposal`，保留同一 revision、保护规则与用户确认流程。
5. 用本地工作流结果恢复、服务端轨迹删除和来源可追溯的地点照片完善旅行现场 UI。照片没有可靠授权时继续占位。
6. 端到端验收初始规划、预算变更、对话/手动候选、确认、移动发现和剩余路线更新，明确区分真实 Provider 与 Mock。

上述顺序不需要建立第二个行程版本数据库。日期/费用行数据可能需要新增领域合同及数据库迁移；是否落库应在产品 schema 确定后再决策。对话工作流的历史存储按当前产品约束保留在浏览器，不建立服务端 Workflow 历史表。
