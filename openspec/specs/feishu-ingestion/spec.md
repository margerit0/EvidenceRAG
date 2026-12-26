# 飞书只读接入 Specification

## Purpose

核对 Wiki 子树或云盘文件夹，按清单和下载进度恢复采集。

[实现入口](../../../src/zhrag/feishu_ingestion.py) · [相关测试](../../../tests/test_feishu_ingestion.py) · [飞书客户端](../../../src/zhrag/feishu_app.py)

## Requirements

### Requirement: 登记权限

系统 SHALL 仅允许已获目标受限库成员授权的管理员登记 Wiki 子树或云盘文件夹。

#### Scenario: 登记到全员库

- **WHEN** 管理员选择全员库接入飞书
- **THEN** 返回 409 `feishu_private_library_required`，不创建来源。

### Requirement: 分页检查点

系统 SHALL 保留已完成的列表页及下一页游标。

#### Scenario: Wiki 后续页失败

- **WHEN** 获取下一页因网络故障中断，在检查点仍有效时重新领取任务
- **THEN** 从待处理页继续，清单完整前不交付新批次。

#### Scenario: 检查点失效

- **WHEN** 检查点已超过 30 分钟，或上次采集发现分页游标无效
- **THEN** 从根节点重新列举，不能将过期的部分清单交给发布流程。

### Requirement: 清单一致性

系统 SHALL 在下载后再次核对来源清单，保留最近一次完整采集的批次直到新批次核验通过。

#### Scenario: 下载期间资料发生变化

- **WHEN** 下载前后的挂载清单不一致
- **THEN** 记录 `feishu_inventory_changed`，放弃本轮检查点，下次重新采集。

### Requirement: 文件失败

系统 SHALL 记录失败路径和下载阶段，避免将下载失败推断为来源删除。

#### Scenario: 附件暂时不可用

- **WHEN** 同一清单内文档读取成功但附件下载失败
- **THEN** 保留已完成的文档，重试失败附件，完成前不发布部分清单。

### Requirement: 多处挂载

系统 SHALL 保留同一资料的多个来源位置。

#### Scenario: 同一文档出现在两个节点

- **WHEN** 两个 Wiki 节点引用同一文档
- **THEN** 采集结果保留两个挂载位置供核对。

### Requirement: 权限恢复

系统 SHALL 隔离失去授权的来源，拒绝未经核验的恢复。

#### Scenario: 来源读取被拒

- **WHEN** 飞书报告范围无权访问且管理员在复核前尝试解除隔离
- **THEN** 返回 409 `feishu_access_unverified`，受影响库的调查、引用原件和回滚均不可用。

#### Scenario: 复核完成后恢复

- **WHEN** 完整核验已通过且仍在有效期，管理员在没有核对任务运行时确认恢复
- **THEN** 解除该来源的隔离并递增发布代次，隔离前的草稿再次发布时返回 `stale_library_release`。

### Requirement: 临时故障

系统 SHALL 区分上游暂时失败与权限撤销。

#### Scenario: 飞书暂时不可用

- **WHEN** 服务返回 HTTP 503
- **THEN** 保留来源授权状态并记录可重试故障。

### Requirement: 网页应用凭证

系统 SHALL 允许目标受限库的已授权管理员在网页直接填写 App ID 和 App Secret，验证成功后加密保存；响应、审计和浏览器持久化存储 SHALL 不包含 App Secret。

#### Scenario: 保存成功

- **WHEN** 已授权管理员填写有效应用凭证并点击验证保存
- **THEN** 显示已保存的 App ID，清空密码框，来源表单选中该应用，数据库仅保存 Secret 密文。

#### Scenario: 无权限配置

- **WHEN** 非管理员、失效会话、非本库成员或全员库尝试读取或保存凭证
- **THEN** 拒绝请求，不调用飞书验证接口，不创建凭据文件。

#### Scenario: 验证失败

- **WHEN** App Secret 无效、应用 ID 不匹配、输入格式不合法或飞书暂时不可用
- **THEN** 返回固定错误，不回显 Secret，保留已保存的旧凭证及当前来源配置。

#### Scenario: 解密密钥缺失

- **WHEN** 已有凭证密文但解密密钥文件丢失
- **THEN** 拒绝替换保存或使用凭证，不创建替代密钥，提示恢复凭据目录。

### Requirement: 应用绑定与兼容

系统 SHALL 将网页新来源绑定到本库已保存的应用，采集时加载其最新凭证并只遍历登记根节点；历史未绑定来源 SHALL 继续使用原有环境配置。

#### Scenario: 应用尚未配置

- **WHEN** 新来源请求绑定未在本库保存的 App ID，包括只在另一库保存的应用
- **THEN** 返回 409 `feishu_app_not_configured`，不创建来源。

#### Scenario: 轮换凭证

- **WHEN** 管理员成功更新已绑定应用的 Secret，worker 开始下一轮采集
- **THEN** 使用新凭证，无需重启，不改变根节点、同步范围和来源隔离状态。

#### Scenario: 历史来源

- **WHEN** 未绑定网页凭证的历史来源开始采集
- **THEN** 继续使用环境配置，即使同 App ID 已在网页保存也不自动改绑。

#### Scenario: 手动配置已有或隔离来源

- **WHEN** 已授权管理员为已有来源的 App ID 保存凭证并确认用于此来源
- **THEN** 将来源绑定到本库该应用，不改变 App ID、根节点或隔离状态；重新核对成功后仍需管理员确认恢复访问。

#### Scenario: 来源正在采集时绑定

- **WHEN** 管理员在该来源仍有有效采集租约时尝试绑定凭证
- **THEN** 返回 409 `feishu_source_busy`，保留当前配置与检查点。

### Requirement: 网页配置状态隔离

系统 SHALL 防止延迟请求将旧列表或另一知识库的应用写入当前表单。

#### Scenario: 保存后旧列表返回

- **WHEN** 新凭证保存成功后先前发起的列表查询才返回
- **THEN** 保留新保存应用与选中状态。

#### Scenario: 切换知识库

- **WHEN** 保存请求尚未完成时管理员切换到另一知识库
- **THEN** 迟到结果不进入新库的应用列表或来源选择，密码框不保留旧 Secret。
