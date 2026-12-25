# 文档导航

查用户可见行为先看下表。了解下一步请看[路线图](roadmap.md)，开发前阅读[变更流程](development/openspec.md)。[迁移审计](development/spec-audit.md)列出旧路径与归档位置。

## 当前规格

这些规格覆盖已核对的核心场景。各页链接到实现与相关测试，测试文件不保证覆盖每个场景。完整接口、部署条件和实验口径见下方专题。

| 能力 | 范围 |
| --- | --- |
| [混合检索](../openspec/specs/retrieval/spec.md) | 将多路候选合并为可复现的段落顺序。 |
| [候选重排](../openspec/specs/reranking/spec.md) | 限定重排影响的范围并拒绝无效评分。 |
| [快速问答](../openspec/specs/answering/spec.md) | 让单库追问使用当前证据并保留可追溯的引用。 |
| [跨库搜索](../openspec/specs/cross-library-search/spec.md) | 允许用户先查看多个授权库的原文，再决定是否生成答案。 |
| [调查执行](../openspec/specs/agent-investigation/spec.md) | 允许多步查证，展示模型重试，同时限制工具调用和答案发布。 |
| [调查恢复](../openspec/specs/resumable-investigation/spec.md) | 在同一调查内延续证据、预算与已提交的执行结果。 |
| [目录接入](../openspec/specs/knowledge-ingestion/spec.md) | 让资料负责人按来源更新部分文件并检查失败项。 |
| [GitHub 只读接入](../openspec/specs/github-ingestion/spec.md) | 按指定仓库、分支与目录固定提交，核对差异后再发布。 |
| [飞书只读接入](../openspec/specs/feishu-ingestion/spec.md) | 核对 Wiki 子树或云盘文件夹，按清单和下载进度恢复采集。 |
| [图片与扫描件识别](../openspec/specs/ocr/spec.md) | 区分 PDF 本地识别和独立图片的云端异步任务。 |
| [多格式解析](../openspec/specs/document-parsing/spec.md) | 将目录资料转换成可定位的证据，保留原件的结构和数值语义。 |
| [知识库发布](../openspec/specs/library-management/spec.md) | 在网页创建独立受限库，并在切换生效版本前核对变化。 |
| [共享访问控制](../openspec/specs/access-control/spec.md) | 限制账号可读取的知识库与个人调查。 |
| [管理审计](../openspec/specs/audit/spec.md) | 保证授权管理动作及其审计记录一致。 |
| [调查工作台](../openspec/specs/workbench/spec.md) | 让使用者按事件查看每次工具调用与决策。 |

## 实现与运维

- [系统架构](architecture/overview.md) · [历史选型与实验](architecture-decision.md) · [评估与复现](evaluation.md)
- [调查协议](agent.md) · [答案复核](agent-answer-review.md) · [恢复机制](resumable-investigations.md) · [问答接口](answering.md)
- [工作台开发](frontend.md) · [演示指南](workbench-demo.md)
- [身份与审计](identity-access-audit-p0.md) · [共享部署](managed-pilot-deployment.md)
- [试点接入](knowledge-ingestion-pilot-operations.md) · [资料管理](web-library-import.md) · [文件正文与回滚对照](web-library-import.md#文件正文与回滚对照) · [发布回滚](controlled-library-releases.md)
- [嵌入与重排](development/providers.md) · [Milvus 本地验证](development/milvus.md) · [本地产物与文档同步](development/local-artifacts.md)
