# Tasks

## 1. 模型目录

- [x] 1.1 加载与校验独立候选，服务组合测试验证默认模型保留、独立凭据与显式 null 参数。
- [x] 1.2 在调查操作说明中记录目录格式与失败行为，文档布局测试通过。

## 2. Responses 适配

- [x] 2.1 实现完整 Responses 请求与严格解析，合成测试验证 xhigh、无输出上限、模型身份与失败隔离。
- [x] 2.2 支持完整流式完成事件，合成测试覆盖未完成、拒绝、工具输出和原有 Chat 流式兼容。

## 3. 集成与本机验收

- [x] 3.1 运行 Python 全部门禁、前端单元测试、格式、构建和模型选择浏览器回归，记录跳过范围。
- [x] 3.2 在本地 .env 配置候选，使用原创合成输入实测 Responses 完整与流式请求，记录外部结果。
- [x] 3.3 检查活动任务、备份启动器与数据库、更新本机部署快照，验证 readyz、静态资源、候选、Web 与 worker 及库版本。

## Validation

- Python：`uv run pytest` 为 1995 passed、121 skipped；跳过项依赖隔离 PostgreSQL、可选解析器或本地模型资源。Ruff 检查、格式检查和 strict mypy 均通过。
- 前端：52 项单元测试、Prettier、生产构建及 6 项模型选择浏览器回归通过。
- 外部：CafeCode 的非流式与流式 Responses 合成 JSON 检查均通过。供应商返回 `deepseek-v4-1-flash-1017`，由候选的显式 `response_model` 校验；请求仍使用 `deepseek-v4.1-flash-1017`，推理为 xhigh，省略输出 token 上限。
- 本机：活动调查和接入任务为空时完成协调备份，更新快照 `cafecode-f6ffa6c62da6`；readyz、工作台与静态资源、Web 和 worker 验证通过，知识库生效版本与原件校验一致。旧快照与启动器备份保留。

## Workflow follow-up

- 严格校验并归档变更，检查正式规格。
- 复查差异和暂存区，提交、创建 PR、等待 CI 并合并，删除 PR 远端源分支并同步 main。
