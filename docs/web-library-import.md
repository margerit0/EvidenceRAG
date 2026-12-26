# 网页资料管理

在工作台用管理员账号登录并打开「资料管理」。在「切换知识库」中选择目标库，文档目录会显示已发布文档及每份文档的段落数。点击文件即可在右侧「文档检查器」阅读正文；点击「查看版本」返回「版本检查器」，查看生效版本或打开待发布草稿。

受管服务启用网页导入后，可以点击「新建知识库」，填写名称（例如 `RagData`）并创建。新库默认仅创建者可访问，创建后自动选中，可直接上传资料或进入「来源更新」连接 GitHub。首次确认发布前显示「尚未发布」，查询返回未发布状态；创建本身不调用模型或嵌入服务。服务重启后仍可选择该库。

创建失败时保留名称并可重试，同一创建请求不会产生重复库。需要共享资料时，打开[权限管理](#管理知识库权限)。

- 导入时进入「上传资料」，选择「文件夹」或「单个文件」，点击「上传并解析」，核对解析结果后准备发布。未启用多格式接入的服务仍可选择文本文件并点击「准备导入」。发布预览列出新增、更新和未变化的文件，以及发布前后的文档和段落数。
- 移除时在文档目录点击「选择文档」，勾选资料并点击「准备移除」。也可以选中单份文档，在其检查器中准备移除。
- 导入和移除都在点击「确认发布」后生效，新调查从此使用新版本。
- 在「版本检查器」点击「预览回滚」，核对文件变化及两侧正文，再点击「确认回滚」。若其间发生了其他发布或回滚，先刷新版本。

启用目录接入后，「单个文件」也支持 PDF、DOCX、XLSX、PNG 和 JPEG，可一次选择多份原件，并使用与文件夹相同的解析批次、原件复核、大小限制和发布流程。文件名作为相对路径；更新时选回同一来源。旧文本导入支持 UTF-8 的 `.md` 和 `.txt`，单批最多 10 个文件，每个最多 128 KiB，总计最多 512 KiB，切分后最多 300 段。文件名相同的网页导入文档会更新，库里其他文档保留。准备时，新增和更新文件的正文会切分成段落并发给配置的嵌入服务。资料来源的名称和索引也会保存在存储与备份中。

## 管理知识库权限

管理员在「资料管理」首页点击「权限管理」，从下拉框选择要调整的知识库。即使自己没有该库的查询权，也能管理本部署的授权。未启用网页导入时，直接在工作台打开「权限管理」。

1. 选择「仅限成员」时，搜索用户名并勾选允许查询的账号，取消勾选即可撤销授权。管理员也需要在名单中才能查询。若清空名单，所有账号都会失去该库的查询权，管理员仍可重新授权。
2. 选择「所有用户」时，所有已登录的有效账号都可查询，包括以后新增的账号。系统保留成员名单，切回「仅限成员」时可继续编辑。已经配置 GitHub 或飞书来源或应用凭据的知识库只能选择「仅限成员」。
3. 点击「保存权限」使当前库的改动生效，或点「撤销修改」放弃本次编辑。若其他管理员已修改该库，请点「重新加载」，核对最新名单后再编辑。

失去权限的账号无法继续查询该库，也不能再查看涉及该库的历史调查和引用。权限调整不发布新版本，不解除来源隔离。可通过[管理审计](identity-access-audit-p0.md#管理和审计)核对变更。

## 文件正文与回滚对照

「文档检查器」按段落顺序显示所选生效版本的全部索引正文，正文区域可以滚动阅读。对应目录原件可用时，还提供「打开版本原件」和「下载原件」，定位到该版本的解析修订。索引正文保留已发布的切分结果；需要核对原始排版时打开原件。

回滚预览列出当前版本到上一生效版本的逐文件变化。同名但来源不同的文件分别列出。选择文件后，「当前版本」和「回滚后」展示两份完整索引正文及版本号，窄屏按上下顺序显示。变化标记以回滚后的结果为准：

- 「新增」表示恢复当前版本中不存在的文件，当前版本一侧会说明文件不存在。
- 「移除」表示回滚后不再包含当前文件，回滚后一侧会说明文件不存在。
- 「更新」和「未变化」均显示两侧正文，方便逐文件核对。

预览及所选文件正文读取成功后才可确认回滚；两个版本都没有文件时仍可确认版本切换。读取失败会显示原因并提供重试入口，缺失段落不会显示成空文件。切换文件、知识库、刷新版本或取消预览会取消旧请求。「取消回滚」只关闭预览，不改变生效版本。

正文错误会显示错误码、HTTP 状态、知识库、文件、版本及可用请求编号。完整性失败还会区分段落清单异常、缺失段落、来源、摘要或序号不匹配。索引连接和读取异常会记录后端堆栈，数据库错误日志可按请求编号定位；未知错误和非 JSON 网关错误也保留状态码。

这些读取入口沿用资料管理的管理员授权与来源库权限，知识库隔离后不可读取正文、原件或回滚对照。确认回滚仍核验预览时的当前版本、上一版本和代次；过期预览须刷新后重新核对。

## 第一次使用

设好 `ZHRAG_DATABASE_URL`，配置 `.env` 中的嵌入、重排和模型供应商。若管理员和知识库已存在，沿用原有配置。全新的个人环境可执行以下命令，personal 库允许所有已登录账号访问，适合只有你一个账号的实例。

```powershell
$python = '.venv/Scripts/python.exe'
New-Item -ItemType Directory -Force indexes | Out-Null
& $python scripts/manage_identity.py migrate
& $python scripts/manage_identity.py user-add admin --admin
& $python scripts/manage_identity.py library-add personal '个人资料' --all-users
npm.cmd --prefix frontend run build
& $python scripts/serve.py --managed-libraries personal --web-import-uri indexes/personal-imports.db --enable-agent --enable-generation
```

登录服务输出的工作台地址。空库可以直接准备并确认发布第一个版本。CLI 创建受限库时省略 `--all-users`，通过「权限管理」授予访问权。网页新建库自动授予创建者成员权限。管理员可选择本服务挂载的既有库及已获授权的网页新建库。

本机可以指定独立的 Milvus Lite 文件。使用独立的 Milvus 服务时，`--web-import-uri` 填与读连接配置相同的逻辑定位符，再传入 `--web-import-writer-connections` 指向同一实例与数据库的写连接配置。常规检索仍使用读连接配置。通过反向代理时，将上传请求体上限设置为至少 4 MiB，以容纳 JSON 传输开销。保持原有 HTTPS、Cookie 与 SSE 设置。

## 目录导入

用独立的测试 PostgreSQL 和 Milvus 数据启动新版本。在已有的受控库服务命令中加入
`--directory-originals`，等服务应用数据库迁移后，用同一个 `ZHRAG_DATABASE_URL` 和原件路径启动独立 worker。
以下示例从仓库根目录运行，假定测试库 `personal` 和管理员已按上节创建。

```powershell
$python = '.venv/Scripts/python.exe'
New-Item -ItemType Directory -Force indexes | Out-Null
npm.cmd --prefix frontend run build
& $python scripts/serve.py --managed-libraries personal --web-import-uri indexes/ingestion-m2.db --directory-originals indexes/directory-originals --port 8011 --enable-agent --enable-generation
```

在另一个终端使用同一测试数据库配置，再执行：

```powershell
uv sync --locked --extra dev --extra service --extra milvus --extra ingestion --python 3.13
uv pip install milvus-lite==3.2.0
& .venv/Scripts/docling-tools.exe models download --output-dir indexes/docling-models --rapidocr-backend-lang onnxruntime:ch layout tableformer rapidocr
$env:ZHRAG_DOCLING_MODELS = (Resolve-Path indexes/docling-models).Path
$env:HF_HUB_OFFLINE = '1'
& .venv/Scripts/python.exe scripts/directory_ingestion_worker.py --originals indexes/directory-originals
```

日常由进程管理器运行 worker。`--once` 会处理当前可领取的任务后退出，适合离线复验。
目录接收 UTF-8 MD/TXT、PDF、DOCX、XLSX、PNG 和 JPEG。单批最多 50 个文件及 64 MiB。
文本每份最多 128 KiB，其余格式每份最多 16 MiB。准备发布最多 300 个新段落。PDF 最多
100 页，每边最多 2,500 PDF points。Office 解包上限为 64 MiB 和 4,000 个成员，XLSX
每表最多扫描 100,000 个单元格，图片上限为 1,600 万像素。反向代理的单请求上限应覆盖
16 MiB 流式上传。原件目录由 Web 服务和 worker 共用，使用持久化存储。

PDF 使用本地 Docling 和中文 RapidOCR。DOCX 的位置以标题、段落和表格顺序显示。XLSX
按可见工作表和行解析，数据行携带表头语义及单元格范围。公式使用文件中已保存的计算值，
缺少缓存时显示「公式结果未知」。

独立 PNG/JPEG 默认允许所有现有及未来新建知识库使用 AI Studio 云端 OCR。worker 环境配置
`PADDLEOCR_ACCESS_TOKEN`，启动时增加 `--paddle-daily-budget 20` 即可，新建库无需补配名单或重启。
这个预算示例按 UTC 日期限制所有库共享的提交次数。需要限制范围时显式传入
`--paddle-library personal`，可重复指定多个库；旧启动参数中的名单仍会限制范围。
使用 `--paddle-concurrency`、`--paddle-timeout`、`--paddle-model` 控制并发、单次请求超时及模型。
缺少令牌时显示凭据不可用，预算耗尽时延后处理。默认启用云端 OCR 不改变知识库成员权限。
调整允许范围后，已有的 `paddle_library_disabled` 失败项可在网页点击「重试失败项」。
等待额度时任务留在队列。已有任务 ID 会在重启后继续查询。提交结果未知时，先在 AI Studio
检查账号任务和用量，再决定是否提交新批次。

1. 在「资料管理」选好知识库，打开「上传资料」并选择「文件夹」。设置目录来源后选择文件夹，点击「上传并解析」。
   更新同一来源时在下拉框选回原来源。身份按来源和规范化相对路径区分。
2. 在批次里查看上传及解析状态。刷新页面或重启服务后，可从导入设置打开「查看目录批次」。点击「继续上传」，重新选择原文件夹，再点击「补传待上传文件」。
   解析失败可重试。若要替换无效的原文件，修正后提交新批次。
3. 一次目录上传只提交本次选择的资料。可在同一草稿中勾选移除该来源的其他已发布文件。
   失败时可以明确勾选「只准备成功项」。草稿会列出跳过的文件，已有内容继续保留。
4. 点击「准备发布」并核对新增、更新、未变化和移除，再点击「确认发布」。
   如果生效版本已切换，刷新批次与版本后重新准备。回滚可在版本检查器中操作。

「核对原件与解析结果」显示解析位置、待复核页面及失败原因。批次原件由创建批次的管理员复核。
发布后，有权查看调查的成员可从答案点击引用，再点「打开版本原件」。PDF 打开到引用页，
DOCX 和 XLSX 显示对应的标题、段落、表格或单元格范围，并提供该修订的原件下载。图片显示当时原图。
只有旧文本证据时，页面会注明定位精度。
备份时暂停 Web 写入和 worker，给整套备份命令传入 `--originals`。该命令按 PostgreSQL
快照保存已登记版本的向量集合及受管原件。恢复后将新原件目录交给两个进程。完整步骤见
[内网部署与整套备份恢复](managed-pilot-deployment.md)。日常接入、核对及撤权步骤见
[试点资料负责人操作说明](knowledge-ingestion-pilot-operations.md)。

## GitHub 与飞书接入

在「资料管理」中选择知识库，进入「来源更新」，点击「连接来源」登记 GitHub 仓库的指定分支和目录，或飞书 Wiki 子树、云盘文件夹。
两个连接器使用只读应用权限，仅可由已加入目标受限库的管理员登记。GitHub 原件关联核对时的提交，飞书原件关联核对时取得的快照。
GitHub 表单中的「GitHub App 配置」可填写 App ID 并上传 GitHub 下载的 `.pem` 私钥，点击「验证并保存 App」。
后台核对应用身份后加密保存，网页只显示应用名称、编号和保存状态。连接仓库时在「使用的 GitHub App」选择已保存应用；
应用凭据只供当前知识库使用。私钥更新验证失败时保留原配置。已有来源未绑定 App 的，继续使用部署环境中的默认 App。
飞书表单中的「飞书应用配置」直接填写 App ID 和 App Secret，点击「验证并保存飞书应用」。
这两个值从飞书开发者后台的「凭证与基础信息」复制，无需制作或上传凭据文件。验证通过后后台加密保存 Secret，
网页清空密码框并自动选中该应用；更新验证失败时保留原配置。连接资料时选择本库已保存的应用，填写 Wiki 根节点
或云盘文件夹 Token、租户文档域名。仍需在飞书为应用授予目标根节点的阅读权限；同步只遍历该根节点及其子树。
旧来源未绑定网页应用的继续使用环境配置。轮换 Secret 后，绑定来源在下一轮采集加载新凭证，无需重启。
已有来源（包括隔离来源）可在快照检查器填写同一 App ID 的 Secret，验证保存后点击「将应用用于此来源」。
然后点击「重新核对权限」或「立即核对」；隔离来源核对成功后仍需确认恢复访问。配置不会改变根节点或 App ID。
远端批次有解析失败项时无法跳过。先解决失败项，再核对完整的移除清单。
可点击「立即核对」，通过「查看最新差异」检查新增、更新、移除和跳过的资料，再准备并确认发布。

核对中断和恢复条件见 [GitHub 规格](../openspec/specs/github-ingestion/spec.md)与[飞书规格](../openspec/specs/feishu-ingestion/spec.md)。
应用和 worker 配置见[知识接入部署](managed-pilot-deployment.md#知识接入部署)，发布前抽查原件及
来源撤权后的操作见[试点资料负责人操作说明](knowledge-ingestion-pilot-operations.md)。

飞书凭证配置接口为 `GET /api/admin/directory-ingestion/{library}/feishu-apps` 和
`PUT /api/admin/directory-ingestion/{library}/feishu-apps/{app_id}`，保存请求只包含 `app_secret`。
返回值只包含 `app_id` 和 `updated_at`，列表以 `apps` 包装。登记飞书来源时设置 `use_saved_app: true`
以绑定本库已保存的应用；省略该字段保留旧环境配置行为。接口仅允许本库已授权管理员使用。
已有来源通过 `POST /api/admin/directory-ingestion/{library}/feishu/{source}/app` 显式绑定其 App ID 对应的本库凭证，
无需请求体；采集租约有效时返回 `feishu_source_busy`，绑定不会自动核对或解除隔离。

## 草稿、回滚和恢复

回滚预览读取指定版本正文和旧版文件名时，会先校验并加载该版本已有的 Milvus 集合。服务重启后历史集合尚未加载也可正常对照；集合缺失或正文校验失败时仍显示失败状态。

迁移 003 保存导入和移除的准备收据、基础版本和文件摘要。刷新页面或重启服务后，在资料管理页选择原来的库，再到「版本检查器」打开「待发布草稿」。切换发生后，基于旧版本准备的草稿不再能发布。若浏览器没有收到确认，可以重试同一次发布或回滚，也可以刷新查看生效版本。

准备好的版本在 PostgreSQL 与 Milvus 分开存放。移除准备会复用保留资料的稠密向量，并用剩余段落重建稀疏索引。完整集合写入并通过发布校验后，PostgreSQL 才会登记。移除最后一份资料会发布一个零段落版本，检索返回空结果，仍可重新导入或回滚。

发布和回滚沿用[受控发布](controlled-library-releases.md)的版本和代次比较。生效指针、收据和审计同事务提交。旧调查使用各自的版本快照，引用和恢复依据当前账号授权。备份参见[整套备份恢复](managed-pilot-deployment.md)。进程若在向量集合写入后、登记前中断，可能留下未登记的集合，复验时应保留所有已经登记的集合。

## 复验

文件正文与回滚对照的离线回归使用原创合成资料，覆盖全部段落顺序、固定版本、单侧文件、同名来源、权限失效、过期预览、读取失败重试与切换请求竞态。浏览器场景覆盖浅色、深色及 390 px 窄屏。

```powershell
uv run pytest tests/test_library_documents.py tests/test_doc_layout.py
npm.cmd --prefix frontend run test:e2e -- library-content.spec.ts
```

上述回归使用替代数据库及向量存储和合成 HTTP 响应。本次新增的正文及对照能力尚未执行真实 PostgreSQL、Milvus 与浏览器联合验收；下方历史验收记录的范围保持原样。

按 [共享试点](identity-access-audit-p0.md#共享试点联合验收) 配置测试 PostgreSQL、Milvus Lite、OpenSSL 和 Chromium。以下命令使用原创合成资料和离线供应商。

```powershell
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:pilot -- --grep "admin imports"
```

### 2026-11-24 本机验收

网页资料管理专项在 PostgreSQL 17.12、Milvus Lite 和回环 HTTPS Chromium 上通过。管理员在空库发布两份资料，检查清单和段落数，移除一份后从新版检索，仍能从旧调查打开原引用。测试还覆盖了网页回滚、过期操作、重复确认、清空后重启和重新导入，并逐条比对 PostgreSQL 生效版本、切换收据和审计。两次移除均未调用嵌入服务。

#### 原网页导入验收

在 PostgreSQL 17.12、Milvus Lite 和回环 HTTPS Chromium 上，三项联合验收全部通过。网页场景从空库开始，验证了非法格式及超限文件拒绝、草稿重启后可见、确认前后的检索边界、重复请求、过期草稿、CLI 回滚、审计与跨版本引用。

同名更新只向离线嵌入供应商发送了一个更新后的段落，未重新发送保留文档。仅能访问全员库的账号无法调用导入接口或检索手册库，其重排和模型输入中的手册测试代号均为零。所有资料均为原创合成数据。
