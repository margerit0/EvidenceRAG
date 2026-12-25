# Proposal

## Why

资料管理员已安装只读 GitHub App，但当前网页只能登记仓库范围，App ID 和私钥仍需运维在 worker 环境中配置。需要让管理员在同一工作台完成应用凭据配置，并由后台使用保存的凭据同步文档。

## What Changes

- 在 GitHub 接入中增加 App ID、PEM 私钥上传及保存验证，连接仓库时选择已保存的 App。
- 凭据按知识库和 App ID 隔离，私钥加密保存，网页和审计只返回应用名称、编号、指纹及更新时间。
- 验证私钥类型和实际 GitHub App 身份；失败时保留之前的有效凭据。
- worker 在同步时读取来源绑定的应用凭据；旧来源继续使用环境变量配置。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `github-ingestion`: 增加管理员网页配置凭据、按知识库隔离存储和来源应用绑定。

## Impact

影响 GitHub 客户端、来源服务、数据库迁移、后台 worker、资料管理表单与部署说明。service 增加 cryptography 依赖；数据库保存密文，解密密钥存于受限的部署目录，须与 Web 和 worker 共享并单独备份。已有环境变量接入保持兼容。
