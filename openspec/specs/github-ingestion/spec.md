# GitHub 只读接入 Specification

## Purpose

按指定仓库、分支与目录固定提交，核对差异后再发布。

[实现入口](../../../src/zhrag/github_ingestion.py) · [相关测试](../../../tests/test_github_ingestion.py) · [GitHub 客户端](../../../src/zhrag/github_app.py)

## Requirements

### Requirement: 登记权限

系统 SHALL 仅允许已获目标受限库成员授权的管理员登记 GitHub 来源。

#### Scenario: 登记到全员库

- **WHEN** 管理员尝试把仓库接入全员库
- **THEN** 返回 409 `github_private_library_required`，不创建来源。

#### Scenario: 管理员未加入目标库

- **WHEN** 管理员未获该受限库的成员授权就尝试登记来源
- **THEN** 拒绝登记，不能借管理权限读取仓库资料。

### Requirement: 采集范围

系统 SHALL 按指定仓库、分支和目录遍历文件，保留路径大小写，并列出跳过项。

#### Scenario: 目录内含特殊条目

- **WHEN** 指定目录包含仅大小写不同的两个普通文件、符号链接、子模块和 Git LFS 指针
- **THEN** 分别保留两个文件，列出后三类跳过原因，不跟随链接或采集同级目录的文件内容。

### Requirement: 固定提交

系统 SHALL 在目录树不完整时记录选定的提交，禁止将部分清单当成完整快照。

#### Scenario: 回退遍历仍被截断

- **WHEN** 递归结果不完整且逐层遍历也未取全
- **THEN** 记录 `github_tree_incomplete` 和待处理提交，不推进采集版本。

### Requirement: 下载续传

系统 SHALL 在同一提交上继续未完成的下载。

#### Scenario: 下载中途分支前移

- **WHEN** 部分文件已下载，网络中断后分支指向新提交
- **THEN** 重试仍处理原提交，已完成的文件无需重复下载。

### Requirement: 限流处理

系统 SHALL 将有明确限流信息的响应作为可重试失败。

#### Scenario: 遇到限流

- **WHEN** GitHub 返回 429，或返回 403 且明确指示限流余额为零或提供 `Retry-After`
- **THEN** 按 `github_rate_limited` 安排重试，限流本身不触发隔离。

### Requirement: 来源隔离

系统 SHALL 在无法确认仓库访问权时隔离来源，阻断整个受影响库的内容访问。

#### Scenario: 核对时仓库授权已撤销

- **WHEN** 已发布来源在核对时确认无权读取仓库
- **THEN** 拒绝读取该库的历史调查和引用原件，禁止发布与回滚，其他库仍按各自授权访问。

#### Scenario: 未核验即恢复

- **WHEN** 管理员在隔离后尚未完成权限核验就请求恢复
- **THEN** 返回 409 `github_access_unverified`，保持隔离。

#### Scenario: 授权恢复尚未确认

- **WHEN** 隔离后核验成功但管理员尚未解除隔离
- **THEN** 保持库的内容访问限制。

### Requirement: 网页应用凭据配置

系统 SHALL 允许获目标受限库成员授权的管理员填写 App ID 并上传 RSA PEM 私钥，验证实际 GitHub App 身份后保存。

#### Scenario: App 身份验证成功

- **WHEN** 管理员提交有效私钥且 GitHub /app 返回同一 App ID
- **THEN** 保存该库的应用凭据并返回应用编号、名称、指纹和更新时间。

#### Scenario: 身份或密钥无效

- **WHEN** 私钥无效、App ID 不匹配或 GitHub 验证失败
- **THEN** 返回固定错误码，保留此前的有效凭据，不返回提交的私钥。

#### Scenario: 非成员管理员修改凭据

- **WHEN** 管理员未加入目标受限库却读取或修改应用凭据
- **THEN** 拒绝请求，不读取私钥或发出 GitHub 验证请求。

#### Scenario: 保存后旧列表响应返回

- **WHEN** 应用保存成功后，保存前发出的配置列表请求才返回
- **THEN** 界面保留新保存的应用及来源应用选择，不被旧列表覆盖。

### Requirement: 私钥隔离保存

系统 SHALL 按知识库和 App ID 隔离凭据，数据库只保存加密私钥，部署解密密钥由受限文件保管，API 和审计不返回秘密材料。

#### Scenario: 检查数据库和界面

- **WHEN** 保存后查询数据库、凭据状态和审计
- **THEN** 数据库不包含 PEM 原文，状态和审计不包含私钥、JWT、安装令牌或密文。

#### Scenario: 解密密钥缺失

- **WHEN** 已保存密文但部署解密密钥缺失或不可读取
- **THEN** 返回凭据不可用错误，不生成替代密钥覆盖原密钥。

### Requirement: 来源应用绑定

系统 SHALL 允许新 GitHub 来源选择当前知识库已保存的 App，worker 在同步时使用最新保存的对应凭据；未绑定 App 的来源保留环境变量方式。

#### Scenario: 绑定后重新启动 worker

- **WHEN** 来源绑定已保存 App，worker 重新启动并核对该来源
- **THEN** 使用该库保存的 App 凭据读取指定安装和仓库，保持只读范围和固定提交行为。

#### Scenario: 引用另一库的 App

- **WHEN** 管理员登记来源时只在另一知识库保存过同一 App ID
- **THEN** 拒绝登记，不借用另一库的凭据。

#### Scenario: 保留旧来源

- **WHEN** 旧来源未绑定 App ID
- **THEN** 继续读取 ZHRAG_GITHUB_APP_ID 和 ZHRAG_GITHUB_PRIVATE_KEY_FILE。
