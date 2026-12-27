## Why

在调查模型菜单中为 DeepSeek 添加供应商选择，复用检索功能已配置的硅基流动凭据。
用户可以在原模型位置切换生成渠道，暂停或补充信息后仍沿用创建调查时的选择。

## What Changes

- DeepSeek 模型行支持悬停、点击和键盘打开供应商子菜单。
- 调查接口接收独立的生成供应商选择，并在恢复持久调查时沿用原选择。

## Capabilities

### Modified Capabilities

- `agent-investigation`: DeepSeek 调查可选择生成供应商。

## Impact

- 工作台模型菜单、调查 API 和持久调查配置。省略生成供应商的客户端继续使用现有配置。
