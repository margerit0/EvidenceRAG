## Context

DeepSeek 候选已由服务环境配置，检索切换也已读取 `SILICONFLOW_API_KEY`。

## Decisions

- 使用已有公开模型 ID 和单独的 `generation_provider` 字段。硅基流动通过 Chat Completions 接收其正式模型 ID，原候选继续使用自身协议与参数。
- 把生成供应商写入现有调查请求记录，并使用实际生成器指纹校验恢复配置。
- 由能力接口公布每个候选可用的替代供应商，工作台据此展示子菜单。
