# 系统架构

## 从资料到回答

1. 资料负责人通过[接入流程](../knowledge-ingestion-pilot-operations.md)提交来源。工作台展示草稿差异，确认后通过[受控发布](../controlled-library-releases.md)切换版本。
2. 共享服务以 PostgreSQL 管理账号、会话、成员、审计和调查。按[权限](../identity-access-audit-p0.md)选择库及对应索引，限制证据的读取范围。
3. [在线检索](../../src/zhrag/retrieval/online.py)合并稠密和稀疏候选，在配置范围内重排。检索实验和线上配置分别记录，见[融合决策](decisions/001-fusion.md)。
4. [快速问答](../answering.md)按轮检索。跨库搜索先展示命中，用户可以基于搜索快照请求合成。调查模式由[调查执行器](../../src/zhrag/agent.py)分步检索、读取和引用证据。
5. [工作台](../frontend.md)展示事件和证据。[恢复决策](decisions/002-recovery.md)说明中断后哪些调用可以继续。

## 决策与历史依据

| 维护问题 | 采用的方案 | 历史依据 |
| --- | --- | --- |
| 检索结果如何复现 | [按排名融合](decisions/001-fusion.md) | [技术栈](technology.md) · [模型用法](models.md) |
| 调查如何中断与继续 | [持久化边界](decisions/002-recovery.md) | [历次修订](history.md) |
| 多人如何安全地切换知识库版本 | [发布事务](decisions/003-publication.md) | [发布手册](../controlled-library-releases.md) |
| 哪些原件会交给云端识别 | [识别路径](decisions/004-ocr.md) | [资料负责人操作](../knowledge-ingestion-pilot-operations.md) |

## 维护边界

[当前规格](../index.md)定义行为。[架构决策索引](../architecture-decision.md)链接到历史选型和[成本假设](planning.md)，并保留由同步脚本维护的实验记录。[评估](../evaluation.md)记录实验范围与复现方法。后续重要决策在 decisions 下记录背景、取舍、影响及替代关系。
