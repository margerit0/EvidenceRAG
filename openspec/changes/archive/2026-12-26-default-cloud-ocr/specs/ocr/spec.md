## MODIFIED Requirements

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
