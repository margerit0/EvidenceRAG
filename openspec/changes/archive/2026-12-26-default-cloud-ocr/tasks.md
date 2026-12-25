# Tasks

## 1. 默认策略与兼容性

- [x] 1.1 将解析器和 CLI 的未指定名单改为全库策略，通过现有库、运行中新建网页库和显式名单的 PostgreSQL 回归验证。
- [x] 1.2 更新 OCR 规格、架构说明及部署操作文档，通过 OpenSpec strict 与文档布局测试验证。
- [x] 1.3 验证默认启用仍保留凭据、预算、成员访问与任务续查检查，使用离线 OCR 响应运行回归测试。

## 2. 本机部署与集成

- [x] 2.1 完成全量 pytest、Ruff check/format 和 strict mypy，记录通过结果。
- [x] 2.2 检查活动任务并备份数据库与启动器，更新快照和启动参数；验证就绪、静态资源、进程及库版本、原件摘要。
- [x] 2.3 仅重试受 `paddle_library_disabled` 影响的失败图片，使用真实 OCR 服务验证处理完成并记录状态。

## Validation

- 全量后端：2005 passed、8 skipped；Ruff check/format 和 strict mypy 通过。
- 目录格式及文档布局：30 passed、5 skipped；使用本机解析依赖补验 OCR 场景：5 passed。
- OpenSpec strict 通过；就绪、工作台及全部页面入口静态资源返回 200。
- 本机真实云端 OCR：受名单限制的 PNG 重试后为 ready，保存任务标识并产生解析文本；知识库生效版本和既有原件摘要保持一致。

## Workflow follow-up

- 归档 OpenSpec 变更，复验规格和文档布局。
- 创建 PR，等待 CI，通过后合并并删除远端源分支，同步干净的本地 main 工作树。
