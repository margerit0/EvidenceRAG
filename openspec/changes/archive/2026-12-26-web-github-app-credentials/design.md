# Design

## Context

来源当前只保存安装 ID、仓库 ID 和分支目录，GitHubApp 使用环境变量生成 JWT。Web 和 worker 已共享 PostgreSQL 和原件目录，但必须让新增凭据在部署升级和进程重启后继续可用。

## Goals / Non-Goals

Goals: 管理员可上传 GitHub 下载的 RSA PEM，验证 App ID 后保存，为来源选择应用，并在后台同步中使用。保留旧来源行为。

Non-Goals: 不在浏览器中签名或保存长期私钥，不自动修改 GitHub 仓库安装权限，不把 PDF 或图片识别凭据并入此次修改。

## Decisions

- 新增按 library_id/app_id 标识的 github_apps 表，只保存 Fernet 密文和非秘密元数据。github_sources 增加可空的 app_id 及外键。
- service 依赖 cryptography，验证 RSA 私钥并签发短期 JWT，请求固定 GitHub /app 接口核对 App ID；验证失败不覆盖原配置。
- 首次保存时生成部署解密密钥，使用 io_utils 私有文件端口限制 POSIX 权限或 Windows ACL。默认目录为原件目录的同级 credentials 目录，可由 ZHRAG_GITHUB_CREDENTIALS_DIR 指定；Web 与 worker 必须读取同一目录。解密密钥不进入数据库、API 或 Git。
- 凭据服务每次读取和修改重新核验管理员会话、受限库成员权限。审计只记录动作、应用编号、知识库与操作人，不记录 PEM、JWT 或密文。
- 新来源可绑定已保存 App；app_id 为空时沿用环境变量。同步时按来源的知识库和 App ID 读取最新有效凭据。
- 前端提供独立应用配置表单，文件只在提交时读取并发送至本服务，成功后清空文件选择。界面显示保存状态并允许选择 App。

## Risks / Trade-offs

部署解密密钥丢失时已有密文不可读取，须恢复原密钥。数据库和密钥目录分别备份。真实 GitHub 验证依赖网络；离线和限流失败保留旧配置。

## Migration Plan

新增迁移 013；旧来源 app_id 默认为 NULL。完成合成授权、密文、失败覆盖、重启和后台采集测试及工作台浏览器回归。通过项目门禁后归档规格，更新本机部署并验证 Web/worker，创建 PR 并按项目流程收尾。
