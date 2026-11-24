# 网页导入资料

在工作台用管理员账号登录，点击「导入资料」。选择知识库和文件，点击「准备导入」。页面会列出新增、更新和未变化的文件，以及发布后的文档和段落数。确认后点击「确认发布」，新调查就会使用新版本。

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

## 草稿、回滚和恢复

迁移 003 保存准备收据、基础版本和文件摘要。刷新页面或重启服务后，在导入窗口选择原来的库即可找回仍匹配当前版本的草稿。切换发生后，基于旧版本准备的草稿不再能发布。若浏览器没有收到确认，刷新可查看当前已生效的版本，也可以重试原来的确认。

准备好的版本在 PostgreSQL 与 Milvus 分开存放。只有在完整集合写入并通过原有发布校验后，PostgreSQL 才会登记。确认发布使用现有的版本和代次比较，生效指针与审计同事务提交。回滚继续使用 [受控发布 CLI](controlled-library-releases.md)，旧调查使用各自的版本快照。备份参见 [整套备份恢复](managed-pilot-deployment.md)。进程若在向量集合写入后、登记前中断，可能留下未登记的集合，复验时应保留所有已经登记的集合。

## 复验

按 [共享试点](identity-access-audit-p0.md#共享试点联合验收) 配置测试 PostgreSQL、Milvus Lite、OpenSSL 和 Chromium。以下命令使用原创合成资料和离线供应商。

```powershell
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:pilot -- --grep "admin imports"
```

### 2026-11-24 本机验收

在 PostgreSQL 17.12、Milvus Lite 和回环 HTTPS Chromium 上，三项联合验收全部通过。网页场景从空库开始，验证了非法格式及超限文件拒绝、草稿重启后可见、确认前后的检索边界、重复请求、过期草稿、CLI 回滚、审计与跨版本引用。

同名更新只向离线嵌入供应商发送了一个更新后的段落，未重新发送保留文档。仅能访问全员库的账号无法调用导入接口或检索手册库，其重排和模型输入中的手册测试代号均为零。所有资料均为原创合成数据。
