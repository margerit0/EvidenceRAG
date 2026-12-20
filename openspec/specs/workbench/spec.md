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
