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
