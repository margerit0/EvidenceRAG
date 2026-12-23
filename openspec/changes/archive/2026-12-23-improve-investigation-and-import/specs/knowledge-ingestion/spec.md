## ADDED Requirements

### Requirement: 单文件多格式接入

系统 SHALL 在单文件选择入口支持 MD、TXT、PDF、DOCX、XLSX、PNG 和 JPEG，复用现有多格式解析、原件、复核与发布边界。

#### Scenario: 选择单个非文本原件

- **WHEN** 用户选择单个 PDF、Office 文档或图片并上传
- **THEN** 原件上传到解析批次，展示解析状态和失败原因，确认发布后才生效。

#### Scenario: 格式与大小限制

- **WHEN** 选择不受支持格式或超限原件
- **THEN** 明确指出文件或限制，不静默丢弃所选文件。
