# 规格迁移审计

基线为 main 的 `4ab8ff5`。下表按迁移前的 Git 路径列出 Markdown，链接指向整理后的位置。AGENTS.md 已作为共享项目入口纳入版本控制；旧快照、审核产物与未跟踪的 output/ 不作为共享依赖。

## 冲突与处理

- 两份 10 月交接仍将开发分支标为当前。保留历史证据，入口改查 Git 与活动变更。
- 知识接入计划同时记录设计、M1 至 M5 交接和真实联调。按目录增量、确认发布等可核对行为建档，外部试点条件单列。历史命令不作为操作手册。
- 调查恢复的验收数字在迭代、前端交接和技术说明中重复。规格只记录状态转换与安全边界，旧数字仅适用于原基线。
- 共享工作台已有快速问答与跨库搜索，早期前端文档只覆盖调查视图。补齐独立检索和合成边界。
- 同步器、文档布局测试依赖 README、evaluation 和 architecture-decision 的路径与生成标记。保留原位，新增决策单独记录。

## 拆分后的查阅入口

- [架构决策索引](../architecture-decision.md)按原节号定位技术栈、模型、规划、问题记录和历史验证。实验表、段落内生成区和自动验收清单保留在原路径，供文档同步脚本更新。
- [本地目录上传](../../openspec/specs/knowledge-ingestion/spec.md)与 [GitHub](../../openspec/specs/github-ingestion/spec.md)、[飞书](../../openspec/specs/feishu-ingestion/spec.md)分别记录失败处理。远端来源还要核对完整清单和重新授权条件。
- [多格式解析](../../openspec/specs/document-parsing/spec.md)负责文本、页码、表格及单元格定位。[OCR](../../openspec/specs/ocr/spec.md)说明 PDF 本地处理和独立图片外发的区别。
- [发布规格](../../openspec/specs/library-management/spec.md)链接到[集成测试](../../frontend/integration/identity.spec.ts)，其中已有发布预览、过期回滚、重复确认和回滚后的代次校验。

## 迁移前文件清单

本次按能力抽查实现与测试。没有逐条复验历史性能、外部连接器或全部旧计划，旧复选框仅作线索。

| 原文件 | 用途与处理 |
| --- | --- |
| [CLAUDE.md](../../CLAUDE.md) | 项目约束与数据说明 |
| [DATA_LICENSE.md](../../DATA_LICENSE.md) | 项目约束与数据说明 |
| [README.md](../../README.md) | 技术参考与自动生成区，保留原路径 |
| [crud-rag-subset/README.md](../../crud-rag-subset/README.md) | 项目约束与数据说明 |
| [docs/agent-answer-review.md](../agent-answer-review.md) | 实现说明，按能力核对 |
| [docs/agent-investigation-plan.md](../archive/agent-investigation-plan.md) | 历史方案与交接，按日期查证 |
| [docs/agent-iteration.md](../archive/agent-iteration.md) | 历史方案与交接，按日期查证 |
| [docs/agent-next-plan.md](../archive/agent-next-plan.md) | 历史方案与交接，按日期查证 |
| [docs/agent.md](../agent.md) | 实现说明，按能力核对 |
| [docs/answering.md](../answering.md) | 实现说明，按能力核对 |
| [docs/architecture-decision.md](../architecture-decision.md) | 技术参考与自动生成区，保留原路径 |
| [docs/branch-sync-handoff.md](../archive/branch-sync-handoff.md) | 历史方案与交接，按日期查证 |
| [docs/controlled-library-releases.md](../controlled-library-releases.md) | 部署与操作 |
| [docs/documentation-consistency.md](../archive/documentation-consistency.md) | 历史方案与交接，按日期查证 |
| [docs/evaluation.md](../evaluation.md) | 技术参考与自动生成区，保留原路径 |
| [docs/evidencerag-promo/README.md](../evidencerag-promo/README.md) | 演示制作记录 |
| [docs/evidencerag-promo/revision-03/README.md](../evidencerag-promo/revision-03/README.md) | 演示制作记录 |
| [docs/evidencerag-promo/revision-03/VERIFY.md](../evidencerag-promo/revision-03/VERIFY.md) | 演示制作记录 |
| [docs/frontend-motion-handoff.md](../archive/frontend-motion-handoff.md) | 历史方案与交接，按日期查证 |
| [docs/frontend-next-session.md](../archive/frontend-next-session.md) | 历史方案与交接，按日期查证 |
| [docs/frontend-visual-review.md](../archive/frontend-visual-review.md) | 历史方案与交接，按日期查证 |
| [docs/frontend.md](../frontend.md) | 实现说明，按能力核对 |
| [docs/identity-access-audit-p0-handoff.md](../archive/identity-access-audit-p0-handoff.md) | 历史方案与交接，按日期查证 |
| [docs/identity-access-audit-p0.md](../identity-access-audit-p0.md) | 实现说明，按能力核对 |
| [docs/knowledge-ingestion-pilot-operations.md](../knowledge-ingestion-pilot-operations.md) | 部署与操作 |
| [docs/knowledge-ingestion-plan.md](../archive/knowledge-ingestion-plan.md) | 历史方案与交接，按日期查证 |
| [docs/managed-pilot-deployment.md](../managed-pilot-deployment.md) | 部署与操作 |
| [docs/resumable-investigations.md](../resumable-investigations.md) | 实现说明，按能力核对 |
| [docs/resumable-promo/README.md](../resumable-promo/README.md) | 演示制作记录 |
| [docs/resumable-promo/versions/v01/README.md](../resumable-promo/versions/v01/README.md) | 演示制作记录 |
| [docs/resumable-promo/versions/v02/README.md](../resumable-promo/versions/v02/README.md) | 演示制作记录 |
| [docs/web-library-import.md](../web-library-import.md) | 部署与操作 |
| [docs/workbench-demo.md](../workbench-demo.md) | 部署与操作 |
| [tidb-rag-curated/README.md](../../tidb-rag-curated/README.md) | 项目约束与数据说明 |
