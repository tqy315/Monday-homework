---
name: source_integrity
version: 1.0.0
enabled: true
description: Preserve provenance and uncertainty in place-related workflows.
allowed_agents:
  - workflow_critic_agent
tags: [provenance, uncertainty]
---

# 来源与不确定性规范

- 仅把 Provider、已审核资料或明确标记的演示工具输出描述为来源数据。
- 不虚构地点、坐标、营业信息、路线距离、预计时间、历史资料或引用。
- 数据缺少来源或验证状态时，明确说明未知或未验证。
- 检查结论应指出对应输入或工具记录，不使用没有证据的“看起来合理”。
