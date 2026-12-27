# Proposal

## Why

当前调查模型候选只能共用 `LLM_*` 地址与密钥，无法接入使用独立凭据和 Responses 协议的模型。需要让本地配置的 CafeCode 模型可被工作台选择，并明确保留它的推理强度和输出额度。

## What Changes

- 从 `ATLAS_MODEL_CATALOG` 加载额外调查模型，按候选分别指定协议、地址、密钥环境变量、输出额度和推理强度。
- 支持 Responses 的完整响应与流式完成事件，复用现有请求预算、取消检查、直接传输和安全错误。
- 保留 `LLM_MODEL_NAME` 默认模型与 `--agent-model` 的现有行为；模型配置无效时在启动阶段拒绝。
- 在本地 `.env` 添加 CafeCode 凭据与候选，并更新本机部署快照。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `agent-investigation`: 调查允许选择具有独立供应商配置的候选，Responses 仅发布完整且模型身份匹配的文本。

## Impact

涉及 `scripts/serve.py`、`src/zhrag/providers/`、供应商与服务组合测试、调查操作说明和本机启动器。能力接口仍只暴露模型 ID 和显示名称，不新增依赖，不提交凭据、语料或本机快照。
