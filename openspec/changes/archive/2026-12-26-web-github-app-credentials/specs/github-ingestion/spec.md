## ADDED Requirements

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
