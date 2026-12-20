# 候选重排 Specification

## Purpose

限定重排影响的范围并拒绝无效评分。

[实现入口](../../../src/zhrag/retrieval/online.py) · [相关测试](../../../tests/test_online.py)

## Requirements

### Requirement: 应用深度

系统 SHALL 仅对配置的应用深度内的候选按分数重排，同分保留融合顺序。

#### Scenario: 高分候选在应用范围外

- **WHEN** 请求深度大于应用深度且尾部候选得分最高
- **THEN** 尾部候选不能借该分数进入重排前缀。

### Requirement: 评分完整性

系统 SHALL 拒绝数量不符或包含非有限值的评分。

#### Scenario: 缺少一个评分

- **WHEN** 重排器对三个段落只返回两个分数
- **THEN** 本次检索报错并停止组装结果。
