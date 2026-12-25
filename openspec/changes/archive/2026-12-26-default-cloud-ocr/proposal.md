# Proposal

## Why

目前图片云端 OCR 只处理 worker 启动时列出的知识库，新建知识库即使已成功获取 GitHub 图片，也会报 `paddle_library_disabled`。用户已授权全部现有及未来知识库默认使用云端 OCR，需要让新库直接沿用部署配置。

## What Changes

- 未指定知识库名单时，默认允许所有现有和以后创建的知识库使用图片云端 OCR。
- 保留显式 `--paddle-library` 名单的限制能力；已配置该参数的部署继续使用其指定范围。
- 保留凭据、每日预算、共享并发、库隔离、成员访问及未知提交结果的检查。
- 更新本机启动配置，移除仅允许 `personal` 的限制，并恢复因该限制失败的图片任务。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `ocr`：未指定名单时允许所有知识库使用云端图片识别，包含 worker 启动后新建的知识库。

## Impact

修改目录接入 worker 与图片解析策略、OCR 回归测试和部署操作文档，无数据库迁移或前端协议变更。默认未提供名单的调用从禁止全部图片外发变为允许所有库；实际提交仍依赖有效凭据及正数预算。
