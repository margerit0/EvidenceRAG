# 管理审计 Specification

## Purpose

保证授权管理动作及其审计记录一致。

[实现入口](../../../src/zhrag/identity.py) · [相关测试](../../../tests/test_identity_p0.py)

## Requirements

### Requirement: 事务一致性

系统 SHALL 在同一事务提交权限变更与相应审计记录。

#### Scenario: 审计写入失败

- **WHEN** 管理员撤销库成员授权时写入审计记录失败
- **THEN** 撤权操作回滚，原权限保持不变，不会留下该请求的成功记录。

### Requirement: 审计查询

系统 SHALL 限制审计查询仅供管理员使用，允许通过请求标识核对操作，并避免在审计响应中暴露敏感内容。

#### Scenario: 普通成员查阅审计

- **WHEN** 普通成员请求管理审计接口
- **THEN** 返回 403。

#### Scenario: 核对成功撤权

- **WHEN** 管理员按被撤权账号查询审计记录
- **THEN** 可核对操作者、目标账号、库、时间、结果和撤权响应的请求标识，返回值不含密码、会话凭据、问题和证据正文。
