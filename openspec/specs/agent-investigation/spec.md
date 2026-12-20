# 调查执行 Specification

## Purpose

允许多步查证，同时限制工具调用和答案发布。

[实现入口](../../../src/zhrag/agent.py) · [相关测试](../../../tests/test_agent.py)

## Requirements

### Requirement: 证据编号

系统 SHALL 跨多次搜索与读取保持已有证据标识稳定。

#### Scenario: 多次搜索后引用

- **WHEN** 读取第二个候选后再搜索
- **THEN** 原证据仍可通过原标识引用。

### Requirement: 步骤上限

系统 SHALL 在步骤耗尽时终止调查且不发布未完成答案。

#### Scenario: 耗尽执行步骤

- **WHEN** 最后一个允许的步骤结束后仍需继续调查
- **THEN** 不再调用模型且不返回部分答案作为最终答案。

### Requirement: 工具预算

系统 SHALL 阻止无效读取消耗实际工具调用额度。

#### Scenario: 候选不存在

- **WHEN** 模型尝试读取未知候选标识
- **THEN** 拒绝执行该次读取，保留剩余工具额度。

### Requirement: 步骤取消

系统 SHALL 在模型返回和工具派发之间检查取消状态。

#### Scenario: 等待模型时取消

- **WHEN** 模型在取消生效后返回工具请求
- **THEN** 不派发该工具调用。
