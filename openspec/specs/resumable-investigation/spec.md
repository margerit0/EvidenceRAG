# 调查恢复 Specification

## Purpose

在同一调查内延续证据、预算与已提交的执行结果。

[实现入口](../../../src/zhrag/investigation_executor.py) · [相关测试](../../../tests/test_investigations.py)

## Requirements

### Requirement: 暂停调查

系统 SHALL 在安全的调用边界暂停，已发出的请求返回后保存可复用的结果。

#### Scenario: 等待模型期间暂停

- **WHEN** 用户在模型调用中请求暂停，模型随后成功返回
- **THEN** 保存这次结果并暂停，继续时复用结果，不重复发起该次模型调用。

### Requirement: 恢复已提交结果

系统 SHALL 在恢复时复用已经持久化的模型结果。

#### Scenario: 提交后崩溃

- **WHEN** 执行器在提交模型结果后崩溃且新执行器接管
- **THEN** 已提交的调用不会重复执行。

### Requirement: 补充信息

系统 SHALL 在补充信息后保持原证据编号与累计预算。

#### Scenario: 澄清后继续

- **WHEN** 用户回答当前澄清问题
- **THEN** 调查沿用此前已消耗的步骤和令牌额度。

#### Scenario: 回答已过期的问题

- **WHEN** 调查已提出新的澄清问题，用户以新请求标识提交上一次的等待标识
- **THEN** 返回 `stale_clarification`，调查仍等待当前问题的补充。

### Requirement: 未知结果

系统 SHALL 在外部调用结果未知时禁止自动重试。

#### Scenario: 调用过程中断

- **WHEN** 进程在外部调用发出后且结果保存前退出
- **THEN** 重启后不会自动重发该调用。

### Requirement: 执行权交接

系统 SHALL 只允许当前执行者在有效代次提交状态。

#### Scenario: 旧执行者晚到

- **WHEN** 新执行者已接管后旧执行者返回结果并清理资源
- **THEN** 旧结果不能覆盖新状态，清理操作不能删除新代次心跳。

### Requirement: 并发控制

系统 SHALL 拒绝基于过期调查版本的新命令。

#### Scenario: 两个页面操作同一调查

- **WHEN** 一个页面已推进版本，另一个页面携带旧版本发出不同命令
- **THEN** 返回 `stale_run_version` 并保留已提交状态。

#### Scenario: 多个执行者争抢同一调查

- **WHEN** 相同恢复命令并发重试，多个执行者同时尝试领取任务
- **THEN** 恢复命令只生效一次，同一时刻只有一个执行者成功领取。

### Requirement: 取消优先

系统 SHALL 丢弃取消后才返回的答案。

#### Scenario: 模型调用中取消

- **WHEN** 取消已生效后被阻塞的模型才返回
- **THEN** 调查保持取消状态，不发布迟到答案。

### Requirement: 恢复配置

系统 SHALL 检查模型与证据快照的一致性。

#### Scenario: 恢复条件改变

- **WHEN** 恢复时模型身份或文档快照与检查点不匹配
- **THEN** 阻止继续执行，避免混用证据或模型。
