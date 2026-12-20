# 多格式解析 Specification

## Purpose

将目录资料转换成可定位的证据，保留原件的结构和数值语义。

[格式解析](../../../src/zhrag/directory_parsers.py) · [文本与任务状态](../../../src/zhrag/directory_ingestion.py) · [相关测试](../../../tests/test_directory_formats.py) · [文本失败测试](../../../tests/test_directory_ingestion.py)

## Requirements

### Requirement: 文本编码

系统 SHALL 拒绝无法按 UTF-8 解析的 Markdown 和纯文本。

#### Scenario: 无效文本

- **WHEN** 上传的文本字节不是有效 UTF-8
- **THEN** 文件标记为 `invalid_text`，默认准备流程不能静默忽略该项。

### Requirement: PDF 边界

系统 SHALL 在解析前检查 PDF 页数和页面尺寸。

#### Scenario: 超长文件

- **WHEN** PDF 超过 100 页
- **THEN** 以 `pdf_page_limit` 拒绝处理。

#### Scenario: 单页尺寸异常

- **WHEN** 页数符合限制，但某页宽或高超过 2500 点
- **THEN** 返回 `pdf_page_dimensions`，不启动该文档的 OCR。

#### Scenario: 部分页没有有效文字

- **WHEN** PDF 转换完成且部分页面没有提取到可用文字
- **THEN** 保留有内容页面的位置，并在警告中列出需要复核的页码。

### Requirement: DOCX 定位

系统 SHALL 保留文档标题层级下的表格顺序。

#### Scenario: 不同章节各有表格

- **WHEN** 解析两个章节中结构相似的表格
- **THEN** 各表格可按所属标题与表格序号分别定位。

### Requirement: XLSX 公式

系统 SHALL 使用已保存的公式结果，避免自行计算缺失值。

#### Scenario: 公式没有缓存

- **WHEN** 可见工作表中的公式没有已保存的计算值
- **THEN** 明确标示结果未知并保留单元格范围。

### Requirement: XLSX 可见性

系统 SHALL 只提取可见工作表中的可见行和列，并将数据与表头关联。

#### Scenario: 存在隐藏的工作表、行和列

- **WHEN** 工作簿包含隐藏工作表以及可见表中的隐藏行和列
- **THEN** 只为可见内容生成带单元格范围的证据，并报告跳过的工作表或行列。

### Requirement: Office 解包

系统 SHALL 在解析文档内容前限制压缩包展开规模。

#### Scenario: 异常成员数量

- **WHEN** Office 文件的压缩包成员超过 4000 个
- **THEN** 以 `office_expansion_limit` 拒绝解析。

#### Scenario: 展开后体积超限

- **WHEN** DOCX 或 XLSX 的压缩包成员声明的展开大小合计超过 64 MiB
- **THEN** 以 `office_expansion_limit` 拒绝解析，避免继续加载文档内容。
