# Proposal

## Why

飞书来源目前只能从服务环境读取 App Secret，网页填写 App ID 后仍无法连接。飞书凭证由开发者后台复制，不适合要求用户制作并上传 JSON 或 PEM 文件。

## What Changes

- 在来源更新中直接填写 App ID 和 App Secret，验证成功后按知识库加密保存。
- 飞书来源选择本库已保存的应用，worker 使用绑定的凭证；旧来源继续使用环境配置。
- 已有及隔离来源可在检查器保存凭证并显式绑定同 App ID，保留根节点与隔离状态。
- 增加凭证权限、失败更新保留旧配置、密钥丢失、切换知识库及密钥轮换的验收。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `feishu-ingestion`：按知识库配置应用凭证，并在指定根节点范围内使用绑定应用采集。

## Impact

新增数据库迁移和飞书凭证存储；修改接入 API、worker 与工作台。复用现有 Fernet 和私密文件写入，不增加依赖。部署保留凭据目录并更新操作文档。
