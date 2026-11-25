# 网页资料管理

在工作台用管理员账号登录并打开「资料管理」。选择知识库后，「已发布资料」显示当前生效版本、文件名和每份文件的段落数。待发布草稿在下方单独预览。

- 导入时选择文件并点击「准备导入」。预览列出新增、更新和未变化的文件，以及发布后的文档和段落数。
- 移除时在清单中勾选资料并点击「准备移除」。预览列出将移除的资料和发布后的文档与段落数。
- 导入和移除都在点击「确认发布」后生效，新调查从此使用新版本。
- 「回滚版本」会列出当前版本和将切回的上一版。点击「确认回滚」执行切换。若其间发生了其他发布或回滚，点击「刷新版本」后再操作。

支持 UTF-8 的 `.md` 和 `.txt`。单批最多 10 个文件，每个最多 128 KiB，总计最多 512 KiB，切分后最多 300 段。文件名相同的网页导入文档会更新，库里其他文档保留。准备时，新增和更新文件的正文会切分成段落并发给配置的嵌入服务。资料来源的名称和索引也会保存在存储与备份中。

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

登录服务输出的工作台地址。空库可以直接准备并确认发布第一个版本。需要限制访问时，创建库时省略 `--all-users`，通过现有管理员授权接口授予访问权。管理员可在导入窗口选择此服务配置的所有受控库。

本机可以指定独立的 Milvus Lite 文件。使用独立的 Milvus 服务时，`--web-import-uri` 填与读连接配置相同的逻辑定位符，再传入 `--web-import-writer-connections` 指向同一实例与数据库的写连接配置。常规检索仍使用读连接配置。通过反向代理时，将上传请求体上限设置为至少 4 MiB，以容纳 JSON 传输开销。保持原有 HTTPS、Cookie 与 SSE 设置。

## 目录导入（知识接入 M1）

用独立的测试 PostgreSQL 和 Milvus 数据启动新版本。在已有的受控库服务命令中加入
`--directory-originals`，等服务应用迁移 004 后，用同一个 `ZHRAG_DATABASE_URL` 和原件路径启动独立 worker。
以下示例从仓库根目录运行，假定测试库 `personal` 和管理员已按上节创建。

```powershell
$python = '.venv/Scripts/python.exe'
New-Item -ItemType Directory -Force indexes | Out-Null
npm.cmd --prefix frontend run build
& $python scripts/serve.py --managed-libraries personal --web-import-uri indexes/ingestion-m1.db --directory-originals indexes/directory-originals --port 8011 --enable-agent --enable-generation
```

在另一个终端使用同一测试数据库配置，再执行：

```powershell
& .venv/Scripts/python.exe scripts/directory_ingestion_worker.py --originals indexes/directory-originals
```

日常由进程管理器运行 worker。`--once` 会处理当前可领取的任务后退出，适合离线复验。
上传使用 UTF-8 的 MD/TXT。单批最多 50 个文件，每个最多 128 KiB，合计最多 2 MiB，
准备发布最多 300 个新段落。工作台会提示跳过的其他格式。原件目录应是持久化存储，
只交给服务和 worker 使用。共享部署时两者需要访问同一个目录。

1. 打开「资料管理」并选择知识库。在「目录导入」中选择新目录来源，再选择文件夹并上传。
   更新同一来源时在下拉框选回原来源。身份按来源和规范化相对路径区分。
2. 在批次里查看上传及解析状态。刷新页面或重启服务后，可选择最近的批次并重新选择原文件夹，
   补传待上传文件。解析失败可重试。若要替换无效的原文件，修正后提交新批次。
3. 一次目录上传只提交本次选择的资料。可在同一草稿中勾选移除该来源的其他已发布文件。
   失败时可以明确勾选「只准备成功项」。草稿会列出跳过的文件，已有内容继续保留。
4. 点击「准备发布」并核对新增、更新、未变化和移除，再点击「确认发布」。
   如果生效版本已切换，刷新批次与版本后重新准备。回滚沿用已发布资料区的操作。

M1 的原件下载与解析预览由创建批次的管理员访问。发布后的段落和引用沿用已有知识库授权。
备份时暂停 Web 写入和 worker，将 PostgreSQL、Milvus 与配置的原件目录一起备份，
恢复时把原件目录交给两个进程，并通过下载端点校验可读性和摘要。原件目录需要单独复制，
现有整套备份命令只导出 PostgreSQL 和 Milvus。

## 草稿、回滚和恢复

迁移 003 保存导入和移除的准备收据、基础版本和文件摘要。刷新页面或重启服务后，在资料管理窗口选择原来的库即可找回仍匹配当前版本的草稿。切换发生后，基于旧版本准备的草稿不再能发布。若浏览器没有收到确认，可以重试同一次发布或回滚，也可以刷新查看生效版本。

准备好的版本在 PostgreSQL 与 Milvus 分开存放。移除准备会复用保留资料的稠密向量，并用剩余段落重建稀疏索引。完整集合写入并通过发布校验后，PostgreSQL 才会登记。移除最后一份资料会发布一个零段落版本，检索返回空结果，仍可重新导入或回滚。

发布和回滚沿用[受控发布](controlled-library-releases.md)的版本和代次比较。生效指针、收据和审计同事务提交。旧调查使用各自的版本快照，引用和恢复依据当前账号授权。备份参见[整套备份恢复](managed-pilot-deployment.md)。进程若在向量集合写入后、登记前中断，可能留下未登记的集合，复验时应保留所有已经登记的集合。

## 复验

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
