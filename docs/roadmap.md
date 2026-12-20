# 后续工作

本页维护候选事项。开始实施时在 [OpenSpec](development/openspec.md) 建立变更并链接到这里。活动范围与完成情况由各变更的 tasks.md 记录。

## 待核实与验收

| 主题 | 下一步与完成条件 | 背景 |
| --- | --- | --- |
| 调查审核 | 对照现有报告器核对认证与多来源统计缺口，保留单来源描述性限制，不重做 v2 旧审核。 | [审核计划](archive/agent-next-plan.md) |
| 离线失败回放 | 区分解析、协议和预算失败。用原创合成事件复验，输入不全时明确报告不可回放。 | [历史验收清单 §13](architecture/verification.md) |
| 调查质量 | 分开记录单次冒烟、稳定性与规划和答案复核的全链路验收。真实付费评估单独安排。 | [调查协议](agent.md) |
| 知识接入 | 核对真实飞书云盘多页游标续取证据，分开记录草稿检查与发布后的员工引用验收。 | [接入历史](archive/knowledge-ingestion-plan.md) · [试点操作](knowledge-ingestion-pilot-operations.md) |
| 接入验收 | 对照 [GitHub](../openspec/specs/github-ingestion/spec.md)、[飞书](../openspec/specs/feishu-ingestion/spec.md) 和 [OCR](../openspec/specs/ocr/spec.md) 的失败与恢复场景，分别标记离线替身已验证项和仍需真实环境确认的条件。 | [资料管理](web-library-import.md) |

旧版云服务、语料许可、环境与实验待核对项保留在[架构验证记录 §13](architecture/verification.md)。采用前核对最新代码、授权及环境。历史计划中的分支、排期和外部操作指令不自动延续。
