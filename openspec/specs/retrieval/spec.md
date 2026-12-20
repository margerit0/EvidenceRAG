# 混合检索 Specification

## Purpose

将多路候选合并为可复现的段落顺序。

[实现入口](../../../src/zhrag/retrieval/fusion.py) · [相关测试](../../../tests/test_fusion.py)

## Requirements

### Requirement: 候选去重

系统 SHALL 在融合时对每一路的同一标识只按最佳名次计分。

#### Scenario: 单路重复命中

- **WHEN** 一路重复返回同一段落
- **THEN** 该段落只得到该路最高名次的一次贡献。

### Requirement: 稳定排序

系统 SHALL 将融合分数相同的候选按标识升序排列。

#### Scenario: 对称名次同分

- **WHEN** 两路互换两个候选的名次且权重相同
- **THEN** 数学上同分的两个候选按标识升序返回。
