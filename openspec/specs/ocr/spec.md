# 图片与扫描件识别 Specification

## Purpose

区分 PDF 本地识别和独立图片的云端异步任务。

[实现入口](../../../src/zhrag/directory_ingestion.py) · [相关测试](../../../tests/test_directory_formats.py) · [Paddle 客户端](../../../src/zhrag/paddle_ocr.py) · [本地解析](../../../src/zhrag/directory_parsers.py)

## Requirements

### Requirement: 本地扫描页

系统 SHALL 使用本地识别处理 PDF 扫描内容，保留页面定位。

#### Scenario: 原生页和扫描页混排

- **WHEN** PDF 同时包含原生文本页和扫描页
- **THEN** 保留正文和识别内容，避免重复输出原生正文，并记录所在页。

#### Scenario: 本地模型未配置

- **WHEN** 本地解析器已安装，但 PDF 任务未配置模型目录
- **THEN** 记录 `docling_models_missing`，不将 PDF 转交云端图片服务。

### Requirement: 按库外发

系统 SHALL 仅允许配置启用的知识库向 Paddle 提交独立图片。

#### Scenario: 未启用图片外发

- **WHEN** 未列入允许范围的库首次处理有效 JPEG
- **THEN** 记录 `paddle_library_disabled`，图片不会提交到云端。

#### Scenario: 图片超过像素限制

- **WHEN** 已启用外发的库首次处理超过 1600 万像素的有效 PNG
- **THEN** 以 `image_pixel_limit` 拒绝提交，不占用云端提交额度。

### Requirement: 额度和并发

系统 SHALL 在新提交前检查跨库共享的并发容量和按 UTC 日期计数的每日预算。

#### Scenario: 其他任务已占满并发额度

- **WHEN** 已有任务占满并发容量，新图片等待提交
- **THEN** 以 `paddle_capacity` 延后处理，不发出请求或扣减当日提交预算。

#### Scenario: 等待预算

- **WHEN** 当日额度已用完且出现新的图片任务
- **THEN** 记录 `paddle_daily_budget` 并延后处理，重启不能重置当日额度。

### Requirement: 任务恢复

系统 SHALL 复用已保存的云端任务标识。

#### Scenario: 轮询前重启

- **WHEN** 提交成功且任务标识已保存后 worker 重启
- **THEN** 按原标识查询任务，不重新上传图片。

#### Scenario: 轮询遇到限流

- **WHEN** 已保存任务标识，查询时供应商返回 `paddle_quota`
- **THEN** 保留任务标识并延后轮询，不重复提交原图。

### Requirement: 未知提交结果

系统 SHALL 阻止自动重复提交结果未知的请求。

#### Scenario: 提交后连接中断

- **WHEN** 无法判断供应商是否已收到图片
- **THEN** 标记 `paddle_submission_unknown`，停止自动重发，批量重试失败项也跳过该文件。

### Requirement: 下载授权边界

系统 SHALL 仅向需要认证的任务接口发送供应商凭据。

#### Scenario: 取得结果文件

- **WHEN** 轮询成功后从结果链接下载识别内容
- **THEN** 下载请求不附带任务接口的 Authorization 请求头。
