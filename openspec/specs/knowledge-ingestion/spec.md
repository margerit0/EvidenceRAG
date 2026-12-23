# 目录接入 Specification

## Purpose

让资料负责人按来源更新部分文件并检查失败项。

[实现入口](../../../src/zhrag/directory_ingestion.py) · [相关测试](../../../tests/test_directory_ingestion.py)

## Requirements

### Requirement: 局部更新

系统 SHALL 对同一来源按相对路径更新提交项，保留没有显式移除的其他文件。

#### Scenario: 部分目录上传

- **WHEN** 来源已有两个文件，本次仅上传其中一个且未选择移除
- **THEN** 草稿保留另一个已发布文件。

### Requirement: 部分失败

系统 SHALL 在本地目录上传明确选择只准备成功项时列出跳过项。

#### Scenario: 跳过解析失败项

- **WHEN** 一个已有文件解析失败，另一个文件更新成功，负责人选择只准备成功项
- **THEN** 草稿列出失败文件并保留其此前内容。

#### Scenario: 远端批次有失败项

- **WHEN** [GitHub](../github-ingestion/spec.md) 或[飞书](../feishu-ingestion/spec.md)批次有解析失败项，负责人请求只准备成功项
- **THEN** 返回 409 `directory_batch_failed`，不生成部分发布草稿。

### Requirement: 失败复核

系统 SHALL 默认阻止含解析失败项的批次直接准备发布。

#### Scenario: 重试无效原件

- **WHEN** 同一份无效文本被再次解析
- **THEN** 文件仍为失败状态且尝试次数递增，使用默认选项准备时返回 409 `directory_batch_failed`。

### Requirement: 上传重试

系统 SHALL 允许重传同一批次中相同序号的相同内容，拒绝用不同内容覆盖已接收的原件。

#### Scenario: 重试改变文件内容

- **WHEN** 同一序号先上传成功，后续请求改为另一份同长度的文件
- **THEN** 返回 409，原件仍可按第一次上传的内容读取。

### Requirement: 解析任务接管

系统 SHALL 在租约过期后允许重新领取任务，仅接受当前尝试在租约内提交的结果。

#### Scenario: 处理原件时执行进程中断

- **WHEN** 原进程未能完成解析，租约到期后另一进程领取文件
- **THEN** 新尝试复用已保存的原件，尝试次数递增，旧尝试的迟到结果不能覆盖新状态。

### Requirement: 单文件多格式接入

系统 SHALL 在单文件选择入口支持 MD、TXT、PDF、DOCX、XLSX、PNG 和 JPEG，复用现有多格式解析、原件、复核与发布边界。

#### Scenario: 选择单个非文本原件

- **WHEN** 用户选择单个 PDF、Office 文档或图片并上传
- **THEN** 原件上传到解析批次，展示解析状态和失败原因，确认发布后才生效。

#### Scenario: 格式与大小限制

- **WHEN** 选择不受支持格式或超限原件
- **THEN** 明确指出文件或限制，不静默丢弃所选文件。
