# Proposal

## Why

文档调查需要在保留当前配置的同时切换 embedding 和 rerank 的供应商。

## What Changes

- 在调查模型旁提供检索供应商选择，默认使用现有环境配置。
- 配置本地密钥后，可选择硅基流动。调查继续使用与已发布索引兼容的 Qwen3 embedding 模型。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `agent-investigation` 支持按调查选择检索供应商。

## Impact

影响调查工作台、调查 API 与执行配置。复用已发布向量及持久调查的创建请求记录。
