# 调查工作台 Specification

## Purpose

让使用者按事件查看每次工具调用与决策。

[实现入口](../../../frontend/src/lib/model.ts) · [相关测试](../../../frontend/src/lib/model.test.ts)

## Requirements

### Requirement: 调用配对

系统 SHALL 按调用实例配对开始和结束事件。

#### Scenario: 连续使用同一工具

- **WHEN** 同一工具连续调用两次
- **THEN** 界面保留两次独立调用记录。

### Requirement: 决策展示

系统 SHALL 在收到对应完成事件后才展示决策内容。

#### Scenario: 决策进行中

- **WHEN** 只有决策开始事件到达
- **THEN** 界面不会提前展示决策内容。

### Requirement: 快速问答发送输入

系统 SHALL 在发送有效问题时立即清空输入，保留发送中的问题，并在失败时恢复可重试草稿。

#### Scenario: 等待答案

- **WHEN** 问题已发送且回答仍在进行
- **THEN** 输入框为空，发送中的问题显示在会话中。

#### Scenario: 发送失败

- **WHEN** 请求失败且账号仍有访问权限
- **THEN** 恢复原问题并展示错误，重试沿用相同幂等请求。

### Requirement: 导入错误诊断

系统 SHALL 显示可定位的错误码、HTTP 状态与可用请求编号，未知错误不可隐藏为通用操作提示。

#### Scenario: 未知服务错误

- **WHEN** 正文接口返回未知错误或非 JSON 错误
- **THEN** 显示请求失败的状态、错误码及可用请求编号，并允许重试。
