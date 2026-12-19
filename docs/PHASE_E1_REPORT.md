# Phase E1 完成报告

## 范围

本阶段只完成 Trip 与 Itinerary 领域模型、状态管理、用户选择记录、不可变版本和迁移。未开始 E2 路线 Provider，也未开始 E3 Agent 重规划 Workflow。

实施依据为 `D:\Downloads\CITY_QUEST_BACKEND_IMPLEMENTATION_SPEC.md` 的 4.4、4.5、6.1、6.3、6.4、6.5 节，以及 CITY QUEST 当前 `docs/ARCHITECTURE.md` 的状态一致性与数据所有权要求。

## 新增结构

- ORM：`Trip`、`Itinerary`、`ItineraryVersion`、`ItineraryStop`、`RouteSegment`、`UserConfirmation`、`UserPlaceSelection`。
- 领域合同：Trip/Itinerary/Version/Stop/Selection/Confirmation 状态、候选输入和只读快照。
- Repository：读取当前版本、历史版本、候选版本、Stops 与用户确认记录。
- Service：创建初始计划、显式选择记录、Discovery 选择、锁定/完成/进行中/跳过状态变更、候选版本、接受/拒绝/撤销、Trip/Itinerary 状态迁移、乐观并发检查。
- Migration：`20261216_0004_itineraries.py`，新建七张行程相关表。所有测试均由 Alembic 从干净数据库执行。

## 状态机与约束

Trip 状态为 `draft → active → completed` 或 `cancelled`。完成和取消是终态。

Itinerary 聚合状态允许 `active ↔ paused`，两者均可进入终态 `archived`。每个当前快照由唯一 `active` ItineraryVersion 表示。

行程版本状态为 `active → superseded`、`candidate → active` 或 `candidate → rejected`。接受候选后当前版本指针和状态版本号在同一事务更新。拒绝不改变当前版本。撤销会复制紧邻的上一个快照成为新的 active 版本，保留完整历史，不回退单调版本号。

候选提交携带 `expected_revision`。创建候选本身也递增聚合 revision，避免两个基于相同旧状态的重规划同时成功。接受、拒绝、撤销及用户状态变更也使用条件更新检查 revision。数据库部分唯一索引限制每个 itinerary 只有一个 active 和至多一个 candidate；每个版本最多一个 in-progress stop。RouteSegment 的起终点通过复合外键限制在所属版本内。

已完成和进行中的 Stop 保持顺序与状态；锁定 Stop 不能被删除、移动或在候选中解锁；初始用户选择的 Stop 不能被删除或改分类。每个候选 Place 必须已有该 itinerary 的 `UserPlaceSelection` 记录。Discovery 来源 Stop 还必须有对应 exploration 的 `selected` 记录。Agent 只能提交提案数据，不能直接写数据库，所有变更由 Service 校验与提交。

## 测试结果

专项命令：`uv run pytest tests/integration/test_itineraries.py tests/integration/test_migrations.py -q`

结果：**13 passed，0 failed**，其中 E1 Itinerary 集成测试为 11 项。覆盖迁移表/索引、初始选择、Discovery 选择门槛、Trip/Itinerary/Stop 状态机、锁定和完成保护、原始选择保护、候选隔离、接受/拒绝/撤销、审计、失败隔离、两 Session 并发冲突和数据库候选唯一性。

新项目数据库 `data/city_quest.sqlite3` 已应用到 `20261216_0004`。表结构检查确认包含 6 张 E1 行程表及三个 Itinerary 状态部分唯一索引。`uv run alembic check` 输出 `No new upgrade operations detected.`

完整命令 `uv run pytest tests -q` 结果为 **74 passed，0 failed**，Phase A 至 Phase D 的 63 项基线回归全部通过。`uv run python -m compileall -q city_quest` 通过。所有测试数据库均在 pytest 临时目录。E1 未调用真实地图服务，也没有 Mock 路线数据。

## E2 计划

等待 E1 审核批准后，核对高德当前步行路线官方文档并实现 Routing Provider Protocol/Adapter、路线几何和坐标系标准化、预算/脱敏调用记录、超时及有界重试。测试使用显式 Mock，不把此前没有执行的高德线上调用描述成真实验证。没有 Key 时明确返回 `provider_not_configured`。
