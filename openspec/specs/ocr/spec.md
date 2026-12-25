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

系统 SHALL 在未显式限制知识库名单时默认允许所有现有及未来新建知识库向 Paddle 提交独立图片；显式指定名单时仅允许名单中的库。实际提交 SHALL 继续受凭据、预算、并发、库隔离与原件访问权限约束。

#### Scenario: 已有库默认启用

- **WHEN** 未显式指定知识库名单，已有库处理有效 PNG 且凭据与预算可用
- **THEN** 提交云端 OCR，不要求单独登记库 ID。

#### Scenario: 运行中新建知识库

- **WHEN** 未显式指定知识库名单，worker 启动后新建的知识库处理有效 JPEG 且凭据与预算可用
- **THEN** 直接提交云端 OCR，无需重启 worker 或追加库名单。

#### Scenario: 未启用图片外发

- **WHEN** 已显式指定知识库名单，名单外的库首次处理有效 JPEG
- **THEN** 记录 `paddle_library_disabled`，图片不会提交到云端。

#### Scenario: 默认启用但缺少凭据

- **WHEN** 未显式指定知识库名单，图片处理任务没有可用 OCR 凭据
- **THEN** 记录 `paddle_credentials`，图片不会提交到云端。

#### Scenario: 未获成员授权查看原件

- **WHEN** 默认启用云端 OCR 的受限库已解析图片，非成员请求查看该图片原件或解析结果
- **THEN** 拒绝内容访问，云端 OCR 默认启用不授予知识库成员权限。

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
