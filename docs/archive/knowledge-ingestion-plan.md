# EvidenceRAG 知识接入与更新实施计划

> 历史档案。分支、任务和验收结论以记录当时为限。当前入口见[文档导航](../index.md)。

交接日期为 2026-11-25，仓库基线为 `D:\rag` 的 `main@efab109`。本文交付设计、实施顺序和验收标准，供新会话开始开发。当前已经运行过的功能和验证记录见[网页资料管理](../web-library-import.md)。开始时先读 [CLAUDE.md](../../CLAUDE.md)，核对实际分支、提交和工作区。

## 1. 要交付的用户体验

管理员在工作台选定知识库后，可以上传整个文件夹，也可以绑定一个飞书知识空间子树、飞书云盘文件夹或 GitHub 仓库目录。系统在后台识别变更、下载和解析资料，展示每份资料的状态、失败原因和内容差异。管理员可以对照原件检查解析结果，再把同一批变更发布成一个知识库版本。员工搜索、问答和调查均可引用该版本的原文位置。数据源持续按计划同步，断线、重复事件和服务重启后可以继续。

| 范围 | 此次实施的选择 |
| --- | --- |
| 本地文件 | 保留原有 UTF-8 Markdown 和文本入口。新增目录上传、PDF、Word DOCX、Excel XLSX、PNG、JPEG。上传和连接器取得的同类文件共用解析器。 |
| 图片 | 使用飞桨 AI Studio 托管的 `PaddleOCR-VL-1.6` 文档解析。服务端显式路由 PNG/JPEG，用户准备 Access Token。无需部署 WeKnora 或配置 Gemini。 |
| PDF / Word / Excel | PDF、DOCX 首选本地 Docling；扫描 PDF 先验收本地中文 OCR。Excel 用 openpyxl 保留行列和数值语义。旧式二进制 `.doc/.xls` 在首版显示转换为 DOCX/XLSX 的提示，收集实际需求后再决定是否加入转换器。 |
| 自动同步 | GitHub App 与飞书自建应用均只读。定时核对是基础能力，GitHub push 可加速调度。自动同步默认生成待审变更；确认发布沿用工作台。按来源自动发布可作为试点后的选项。 |
| 首版权限 | 每个来源绑定一个目标库，只接入与该库读者范围一致的资料。对需要继承逐人、逐文档权限的目录，先拆到权限一致的库，或在实现源 ACL 映射后接入。 |

## 2. 接入现有代码的位置

| 入口 | 已有行为与本次改动 |
| --- | --- |
| [工作台](../../frontend/src/components/LibraryImport.tsx)、[HTTP 路由](../../src/zhrag/service/library_imports.py) | 已有管理员导入、预览、移除、发布及回滚。现有 JSON 接口继续供小文本使用，另加流式二进制上传、批次状态和来源配置。 |
| [资料导入](../../src/zhrag/library_imports.py)、[文档计划](../../src/zhrag/ingest.py) | 现有 `ImportedFile(name, text)` 按文件名生成身份，旧入口限每批 10 个、每个 128 KiB、合计 512 KiB、最多 300 段。复用生成 `DocumentPlan`、构建变更和准备草稿的逻辑，把来源身份、二进制解析、原文定位加在前面。 |
| [发布校验](../../src/zhrag/index_publication.py)、[受控发布](../../src/zhrag/library_releases.py) | 沿用物理集合校验、库版本与代次比较、幂等收据、发布和审计事务。现实现对保留资料复用稠密向量、按完整候选语料重建稀疏索引，按批准备可控制全库重建次数。 |
| [身份与访问](../../src/zhrag/service/access.py)、[调查 API](../../src/zhrag/service/investigations.py) | 草稿、原件、解析预览、来源配置、下载、历史引用和恢复都从服务端检查授权。前端透传业务 ID；凭据和磁盘路径留在服务端。 |
| [PostgreSQL 迁移](../../src/zhrag/migrations/003_library_imports.sql)、[备份和恢复](../../src/zhrag/deployment_backup.py)、[启动入口](../../scripts/serve.py) | 在现有迁移后增量建表。扩展部署配置、备份清单、摘要校验及恢复演练，使新旧版本均可读取引用。 |

## 3. 从原件到发布

1. **登记来源和批次。** 上传来源由管理员选择或创建一个稳定的根目录标识。定时同步以来源配置 ID 发起批次，一次同步固定目标库、范围配置版本、起始游标及本次远端版本。来源范围改变时显示单独的差异预览。
2. **保存原件。** 浏览器用目录选择器传相对路径和文件，按文件上传，服务端流式写入受管目录、校验 SHA-256 后登记。首版在内网试点配置持久化原件目录，保存路径用服务端生成的键。飞书原生文档保存可复验的内容块快照。原件只经授权端点读取。通过 `zhrag.io_utils` 增加所需二进制流写入能力，原件、解析结果和向量均保存在仓库外或 Git 忽略目录。
3. **后台解析。** 独立 Python worker 从 PostgreSQL 领取有租约的任务，逐文件保存进度和结果。先用一套数据库满足单机试点；Web 请求返回批次 ID，浏览器可刷新、查看和重试失败项。设置可配置的字节数、页数、像素数、Office 解包大小、并发及超时；通过真实样本记录默认值与内存峰值。解析器依赖做成 worker 的可选依赖，锁定版本并记录 Docling 模型资源。
4. **形成可审变更。** 对比同一来源在该库的已发布清单，显示新增、更新、移除、未变和失败，能点开原件及解析文本。增量采集可在管理员离线时完成。首版由有权限的管理员点「准备发布」，才将待审变更送入现有管理员草稿流程，避免后台持有登录会话或冒充某个管理员。批次存在失败时保留现行版本，可修复重试；若管理员明确只发布成功项，界面须列明被排除项，它们原来的内容继续保留。
5. **受控发布。** 构建前后核对基础版本及代次。同库的两个来源并发、或同期有人工上传时，把过期批次指向最新有效版本重新计算差异，重新预览。一次发布内可同时增改和移除。发布成功后记录每个对象对应的来源版本及收据。重试仍指向同一发布意图；没有内容或元数据变更时结束为「无变化」。
6. **引用和恢复。** 引用携带库版本、文档修订和位置。应用内受保护视图展示当时原件；飞书链接或 GitHub 链接作为可选的“打开源文档”。普通更新或移除后，有权查看历史的员工仍能复核旧证据。确认撤权时走第 6 节的隔离流程。

### 数据身份与恢复边界

下表列出必须持久保存的信息，具体表名由实现按现有 PG 风格决定。

| 对象 | 关键字段与规则 |
| --- | --- |
| 来源 | 库 ID、类型、根目录或远端范围、显示名、启停、调度、访问策略、凭据引用。审计保存操作人和受影响范围。 |
| 来源文档 | 唯一键包含库、来源和来源内身份。目录上传按规范化相对路径；GitHub 按仓库 ID、连接范围内路径；飞书按租户、对象类型及对象 token，另存 Wiki 挂载节点和路径。同一飞书对象有多个可见挂载时，最后一个挂载消失才进入待移除。不同目录或连接中的同名文件可共存。 |
| 旧数据 | 原网页文件沿用既有 `upload` 身份和大小写规则。目录中的相对路径单独建名空间，展示规范化或大小写冲突供处理。Git 路径保持大小写。旧库可继续发布、回滚及打开历史引用，缺少旧原件时继续显示已有证据。 |
| 文档修订和解析结果 | 原件摘要、远端修订、解析器及模型版本、选项指纹、结构化块、位置、输出摘要。缓存按知识库和处理策略隔离。路径或权限单独变动也要更新元数据；解析器升级可显式触发重解析。 |
| 任务和游标 | 保存批次、文件状态、租约代次、尝试次数、远端任务 ID、错误分类及下一次重试时间。分页检查点、已完整采集游标和已发布版本分别记录。拒绝草稿、处理中断和回滚后，仍能由已保存快照和当前生效清单重算差异。回滚后保留人工决定，不由下一次空变化轮询自动重新发布。 |
| 证据定位 | 保留块到 chunk 的映射及原始定位。跨块的 chunk 可带多个位置。定位不能解析时显示已有页或章节及降级原因，避免生成虚假的精确坐标。 |

## 4. 解析合同与格式验收

| 输入 | 实现细节 | 发布前验收 |
| --- | --- | --- |
| 文件夹、MD、TXT | 浏览器传 `webkitRelativePath`；校验路径、拒绝绝对路径和父级跳转，识别规范化后重名。重复选取同一根按路径更新。局部上传只表示本次提交的文件，移除需显式选择。保留 Markdown 标题分块。 | 两个目录各有一份同名制度；修改其中一份，再只上传该目录。两份资料都可查，只有修改的那份生成新修订。 |
| PDF | Docling 优先解析文字、阅读顺序和表格；逐页识别需要本地 OCR 的扫描页，避免混合 PDF 重复入库文本。保存原始页码，可得时保存区域和表格位置。本方案将云端 PaddleOCR 用于独立图片；PDF 云端回退需显式启用并符合该库外发策略。 | 原生、扫描、混合三类均测。员工打开扫描页能找到金额及单位；表格跨页能核对表头和数据行。对无法可靠解析的页显示待复核。 |
| DOCX | Docling 提取标题、段落、表格和顺序。保存标题路径、段落或表格序号，使用受管原件及结构化预览定位；分页取决于排版软件。 | 两章包含相同术语，引用定位到正确标题和表格。导出旧版本后仍能对应旧修订。 |
| XLSX | openpyxl 逐表处理，按表区与连续行切块，每块携带表头、单位、sheet 名及范围。对合并和多级表头保留原坐标，显示百分比和日期格式。分别读取公式和已存缓存值；缺少缓存的计算结果标记未知，原文件只读。默认导入可见表和可见业务区域，预览列出跳过项。 | 在两张含同名字段的表中问报销限额，答案能区分地区和单位，引用准确到如 `差旅标准!B12:E12`。缺少公式缓存时不输出猜测数值。 |
| PNG、JPEG | 服务端通过飞桨 AI Studio 的异步文档解析 API 提交文件，配置 `PADDLEOCR_ACCESS_TOKEN`、模型、超时、并发和每日预算；凭据仅来自服务端。登记返回的 job ID，轮询后保存逐页解析 Markdown 与可用布局信息，原图随修订保存。引用至少能打开对应原图，区域以服务实际返回为准。 | 用中文截图、拍摄通知和表格图片分别检查金额、日期、否定词、行列。轮询中重启应继续已有任务；额度耗尽暂停队列、可恢复。请求已发出却未取得任务 ID 时记录结果未知，避免静默重复提交。 |

首轮用运行时生成的原创样本做离线回归，再选获准使用的业务样本做真实效果验收。逐项记录实际提取、期望值、定位成功与否、耗时和人工修正点。金额、单位、否定词或引用错位的样本应修复或显式标为待复核。解析质量由实测决定；若 Docling 在试点样本上有稳定失败类型，保留失败用例，按该类型引入第二解析器。

## 5. 两个只读连接器

### GitHub

- 管理员安装 GitHub App 到选定仓库，申请读取仓库内容所需权限。后端用 App 私钥换 installation token 并刷新；配置选定仓库、分支和目录。目录过滤是本应用的接入范围，GitHub App 本身按仓库授权。
- 首次固定当前 commit SHA，遍历所选树并按 blob SHA 读取受支持的文件。递归树标记截断时，逐子树补全；下载和引用都绑定本次 SHA。只读取普通文件，符号链接、子模块和 Git LFS 指针在清单中标出。
- 每次定时核对先取得分支头，再比较路径、blob 和上次完整快照。快进、强推、改名、删除均可通过目标树重建；没有稳定改名证据时按旧路径移除、新路径新增展示。完整遍历成功才生成移除候选。
- 有可达回调时，可接 `push` 及安装授权变更事件。校验签名、按 delivery ID 去重、入队后快速响应；重复、乱序或漏投均以实际分支头和定时核对收敛。内网没有公网回调也能完成自动同步。
- 验收从指定目录导入一版，随后改文件、强推、模拟漏一次推送并变更安装权限。核对最终清单、commit 永久链接、越权隔离和历史原件。

### 飞书

- 管理员创建企业自建应用，后端用 App ID 和 App Secret 获取并刷新租户凭据。启用所需只读能力，并将应用授予试点空间或文件夹的实际读取权。连接时先测试列目录、读正文和下载附件，工作台显示哪一步缺权限。
- 从指定 Wiki 子树或云盘目录分页遍历。分别记录 Wiki 挂载节点、正文对象和路径。新版文档按 blocks 读取正文、标题、表格及必要附件；电子表格按工作表和范围读值，统一生成表格定位；上传附件按实际格式回到第 4 节。确需通过导出读取的类型固定导出修订或记录内容摘要。首版对暂未支持的多维表格或其他对象显示类型及跳过原因。
- 保存对象修改标识或可用修订及内容摘要，处理移动、改名及多挂载。记录分页检查点，读取失败的对象保留上一次成功标记，恢复时补抓。覆盖范围内的目录全部列完且有效时才能判断移除。飞书原文链接同时保存；内部复核使用该批次的内容快照。
- 靠定时增量和定期完整核对交付自动同步。试点应用能订阅对应资源事件时，再以事件触发同一队列。将 429、网络错误、凭据失效、对象撤权分别展示和处理。
- 验收在同一飞书测试范围内修改、移动和删除文件，制造一次分页中断、一次单篇下载失败，再撤销应用读取权限。验证没有误删、旧内容不会跳过补抓、确认撤权后停止交付。

## 6. 权限、可用性与恢复

- **按当前权限交付。** 选择资料源时由试点负责人核对源读者与目标库成员。按库记录允许的解析和模型端点，解析任务外发图片前、送入 embedding 前分别执行策略。无外发权限的图片在预览里显示原因，PDF/DOCX 的本地路径仍可工作。上传路径、原件下载及任务状态沿用库身份隔离。
- **区别普通更新和访问收窄。** 明确收到撤权、安装移除或发现源读者范围收窄后，先隔离受影响资料。首版若只能按库授权，就冻结对应库的资料交付，再重建或调整成员。检索、重排或模型输入、原件、保存的回答、调查事件与恢复均检查隔离状态，回滚不能解除隔离。对不明原因的 403/404 标记访问待核实并限制相关内容；网络错误或分页失败只停止清单推进。无法判定源读者持续一致的来源，仅进入隔离的试点库。同步后才能发现的变更，在界面记录最后成功核对时间，验收实测撤权发现与生效延迟。
- **失败与重试。** 同一对象修订和解析配置至多产生一个有效结果。worker 以租约和条件写入防止过期执行者覆盖新状态。下载、解析和外部调用均在短数据库事务之外执行。未知结果、长期失败和需要新凭据的任务可由管理员定位和重试。引用供应商产物时保存受管副本，避免临时链接过期。
- **运维与备份。** 每个来源展示最后成功核对、已采集版本、已发布版本、待审数量及失败原因；记录解析耗时、云 OCR 页数、限额和重试。审计记录谁配置来源、触发同步、确认发布和隔离。备份恢复包括原件、解析快照、位置映射、PG 和 Milvus；凭据通过部署配置单独供应。先校验摘要再验证旧引用。清理只回收过期且无草稿、已保留版本或调查引用的对象。

## 7. 分阶段实施与退出条件

| 阶段 | 交付 | 完成证据 |
| --- | --- | --- |
| M1 目录上传与持久任务 | 新增来源身份、流式上传、原件存储、任务 worker 和批次页面。先用 MD/TXT 跑通目录、草稿、发布和旧入口。 | 两个同名文件共存；中断重试不重复；旧库、旧 API、过期草稿和回滚通过。 |
| M2 多格式与引用 | 加入 Docling、openpyxl、AI Studio 适配和版本化定位。预览显示原件、失败页及解析文本。 | 第 4 节所有格式有结果，浏览器能从答案打开正确原件和位置；OCR 离线合同和真实账号冒烟分别记录。 |
| M3 GitHub | 完成连接配置、只读认证、定时同步、增改删、差异预览和撤权隔离。按环境验证可选 webhook。 | 固定 commit 的首次同步和漏事件补偿通过；两个来源并发准备不会覆盖彼此更新。 |
| M4 飞书 | 完成 Wiki 与云盘接入、文档/表格/附件分流、断点续抓、变化核对和权限验证。 | 两个入口各跑通一次；改名、移动、部分失败、撤权、重新授权后按新清单恢复均有记录。 |
| M5 联合试点 | 贯通两个账号、三个来源、引用、审计、恢复与容量测量。补齐部署文档和资料负责人操作说明。 | 一个真实更新周期可追溯；隔离后旧答案和引用不可见；从备份恢复能打开允许访问的旧原件。报告实测规模、同步延迟、解析错误和未验证条件。 |

M1 先交付能用的目录导入。M2 与连接器共用同一份修订、定位及任务合同。若首批业务资料主要在飞书，可以在 M1 后互换 M3 和 M4 的优先级。每阶段记录分支、提交、变更、已跑命令和待验证项，新会话据此续接。

### 验证命令与外部准备

后端按仓库既有门禁运行，先执行改动相关用例，交付前再跑完整门禁。具体共享试点环境参数见[内网部署指南](../managed-pilot-deployment.md)和[已有导入验收](../web-library-import.md)。

```powershell
uv run pytest
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
uv run mypy
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run format:check
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:pilot
```

| 真实联调需要准备 | 到位后如何验证 |
| --- | --- |
| AI Studio Access Token，一张允许外发的中文业务图片 | 只通过服务端配置提供令牌。用同一图验证提交、轮询、预算、准确性及原图引用。免费额度按账号控制台当日显示设置。 |
| GitHub App ID、私钥、安装 ID、获准测试的仓库/分支/目录 | 先验收轮询，若部署回调再配置 webhook secret。验证应用只读且仅处理选定范围。 |
| 飞书测试租户、自建应用凭据、已分享的 Wiki 节点和云盘文件夹 | 核对上线的应用权限和实际资源授权。至少准备一篇原生文档、一张表和一张附件图。 |
| 试点 PG、Milvus、可备份的受管原件目录与可用的本地解析模型 | 在独立试点库演练首次部署、升级、服务重启、恢复及访问隔离。 |

这些条件用于实际联调。没有外部凭据时，M1、格式解析、供应商协议测试和来源状态机仍可在本地完成。交接分别记录离线替身测试、真实服务测试和业务人员验收，沿用原 TiDB / CRUD-RAG / Agent 评测口径。

## 8. 新会话启动指令

> 请在 D:\rag 实施 docs/knowledge-ingestion-plan.md。先读 CLAUDE.md，检查 git status、git log 和当前代码，对照计划第 2 节确认基线。先完成 M1，从工作台上传包含同名文件的两个目录并验证发布、重试、回滚和旧入口，再按里程碑推进。图片走飞桨 AI Studio 的 PaddleOCR-VL；PDF/DOCX 走本地 Docling，XLSX 用 openpyxl；GitHub App 和飞书自建应用仅做只读采集。沿用现有知识库发布和访问控制。在交接记录里写明已完成阶段、可复验命令及仍待真实凭据验证的环节。

### M1 开发交接（2026-11-25）

开发分支为 `codex/knowledge-ingestion`，从本地 `main@54c49c7` 创建独立 worktree。
M1 新增 PostgreSQL 迁移 004、按来源隔离的路径身份、逐文件流式上传、原件摘要校验和
独立解析 worker。工作台可以补传、查看原件和解析文本、重试失败项，并通过现有草稿完成发布及回滚。
启动方式和单批限制见[网页资料管理](../web-library-import.md#目录导入)。

```powershell
uv run --extra dev --extra service pytest tests/test_directory_ingestion.py tests/test_library_release_migration.py
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:pilot -- --grep "admin resumes and publishes two directory sources"
```

复验用独立 PostgreSQL、Milvus Lite 和回环 HTTPS Chromium，嵌入服务由离线替身提供。
按[共享试点测试环境](../identity-access-audit-p0.md#共享试点联合验收)准备测试数据库、Chromium 和 OpenSSL。
本机全量 pytest 通过 1,845 项，Ruff、mypy、前端格式、37 项前端单测、生产构建和 4 项共享试点浏览器用例均通过。
M1 浏览器用例验证了服务重启后补传、同名资料共存、部分更新、旧入口、过期草稿、回滚和授权读取。
版本化原件引用和多格式解析进入 M2。飞桨 AI Studio、GitHub App 和飞书真实凭据对应后续阶段。
原件目录在 M1 与 PostgreSQL、Milvus 一起单独备份。自动打包和恢复演练纳入联合试点。

### M2 开发交接（2026-11-25）

分支为 `codex/knowledge-ingestion`，从 M1 的 `2fc923b` 继续。实现提交为
`a427ba6`。迁移 005 保存解析修订、块位置、异步图片任务和每日预算。
发布版本保存原件摘要及解析修订。调查引用从其固定库版本读取段落对应的原件，
每次访问仍检查调查所有者及当前知识库授权。旧网页导入保持原有引用展示。

本机验收使用独立 PostgreSQL 17.12（回环端口 55432）、每轮试点自己的 Milvus Lite
3.2.0 文件及原件目录。嵌入、重排、回答和 AI Studio 响应均使用替身。PDF 中文 OCR
实际在本机运行。Docling 2.152.0 配置 PDFium、两条 CPU 线程、各阶段单页批处理，
使用 Heron `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8`、TableFormer
`fc0f2d45e2218ea24bce5045f58a389aed16dc23` 和 RapidOCR 3.10.0 中文 ONNX 模型。
本机代理访问 `www.modelscope.cn` 时中断了下载。补取时复制 RapidOCR
`default_models.yaml` 中的下载地址，将地址的主机名换为 `modelscope.cn`，其余部分保持一致。
下列文件放入模型目录的 `RapidOcr/`，本机实测摘要与依赖自带清单相符。

| 资源 | SHA-256 |
| --- | --- |
| `PP-OCRv6_det_small.onnx` | `090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f` |
| `ch_ppocr_mobile_v2.0_cls_mobile.onnx` | `e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c` |
| `PP-OCRv6_rec_small.onnx` | `6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884` |

| 原创合成样本 | 实际提取和定位 | 本机专项耗时 |
| --- | --- | --- |
| 原生、扫描、混合 PDF | 原生页提取 `619 CNY`。扫描页提取 `528元`。两页混合文件保留第 2 页扫描文字及区域，原生文字只出现一次。 | 26.02 秒，含冷启动和三次转换 |
| 两页 PDF 表格 | 两页分别保留 `Limit CNY` 表头及数据行，表格块可定位到第 1、2 页。 | 4.33 秒 |
| DOCX 两章同名条目 | 「北岸 / 表格 1」「南岸 / 表格 2」分别定位，第二章金额为 `619 元`。 | 3.91 秒 |
| XLSX 多工作表 | 合并表头、单位、百分比和日期可读，缺公式缓存显示未知。隐藏表、行和列跳过。Chromium 从答案打开 `差旅标准!A2:B2`，更新后旧答案下载仍返回旧工作簿，撤权后受保护访问失效。 | 0.30 秒为解析 |
| PNG / JPEG 离线协议 | 图片上传、轮询、结果 JSONL、含否定词的中文 OCR 示例、区域可用时保存、重启续查、预算等待和未知提交停止重试均有断言。 | 1.22 秒为 PostgreSQL 工作流 |

所测 PDF 表格在两个页面各有表头。没有重复表头的跨页表格保留逐页解析结果与页码，
复核时需要对照原件。DOCX 采用结构化位置。图片提供原图及供应商返回的解析结果。

复验命令从知识接入 worktree 执行。独立数据库连接和 Chromium / OpenSSL 的准备参见
[共享试点验收](../identity-access-audit-p0.md#共享试点联合验收)，模型预取参见[目录导入](../web-library-import.md#目录导入)。

```powershell
uv sync --locked --extra dev --extra service --extra milvus --extra ingestion --python 3.13
uv pip install milvus-lite==3.2.0
$env:ZHRAG_TEST_DATABASE_URL = 'postgresql://m2@127.0.0.1:55432/postgres'
$env:ZHRAG_PILOT_PG_BIN = 'D:/PostgreSQL/server/bin'
$env:ZHRAG_PILOT_OPENSSL = 'D:/Git/usr/bin/openssl.exe'
$env:ZHRAG_DOCLING_MODELS = 'D:/rag/.research_tmp/m2-models'
$env:ZHRAG_TEST_CJK_FONT = 'C:/Windows/Fonts/simsun.ttc'
$env:HF_HUB_OFFLINE = '1'
$env:OMP_NUM_THREADS = '2'
$env:MKL_NUM_THREADS = '2'
$env:NO_PROXY = '127.0.0.1,localhost'
uv run --no-sync pytest tests/test_directory_formats.py --durations=6
uv run --no-sync pytest
uv run --no-sync ruff check src tests scripts
uv run --no-sync ruff format --check src tests scripts
uv run --no-sync mypy
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run format:check
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:pilot -- --grep "directory workbook citations"
npm.cmd --prefix frontend run test:pilot
```

全量 pytest 通过 1,851 项，Ruff、mypy、前端格式、37 项前端单测和生产构建通过。
完整共享试点浏览器验收 5 项通过（4.3 分钟）。工作簿引用专项单独运行也通过。

手机拍照、截图和表格图片的真实 AI Studio 验收待提供 Access Token 及获准外发样本。
用真实账号核对请求及额度、重启时续查同一任务、返回地址与布局字段、金额、日期、
否定词和行列识别，并从回答打开对应原图。业务 PDF/DOCX/XLSX 样本的人工抽查和
内存峰值测量也待安排。试点代码停在 M2。

### M3 开发交接（2026-11-25）

分支 `codex/knowledge-ingestion`，基于 M2 交接 `7e342f6`。实现提交为 `443f7f0`。
迁移 006 记录 GitHub 来源、核对租约、待采集 commit、已采集批次、发布来源收据和隔离状态。
这批改动沿用解析、原件存储、草稿、发布代次和回滚。GitHub 文件路径区分大小写。原件由 Git blob
和本地 SHA-256 双重校验。普通改名显示为两个路径的移除和新增。历史引用指向受保护的原件和
文件采集时的 GitHub commit。内容相同的文件可复用原件、解析修订和采集时的链接。

在受管库的「资料管理 → GitHub 接入」中输入安装 ID、仓库 ID、所有者、仓库名、分支和目录。
选择成员制试点库，先核对读者对该来源及其历史的权限，再登记来源。目录留空表示仓库根。
登记时固定连接范围。安装令牌限制在指定仓库和 `Contents: read`，目录范围由接入服务执行。
支持的文件沿用 M2 解析器和试点上限，
每批最多 50 个文件、64 MiB。符号链接、子模块和受支持文件中的 Git LFS 指针列为跳过。

服务端使用 `--directory-originals` 启用工作台接入。使用相同数据库和原件目录运行现有 worker。
在 worker 的部署环境提供 `ZHRAG_GITHUB_APP_ID` 和 `ZHRAG_GITHUB_PRIVATE_KEY_FILE`，
后者为仅 worker 可读的 GitHub App PEM 路径。系统无可用的 `openssl` 命令时，设置
`ZHRAG_GITHUB_OPENSSL` 为可执行文件绝对路径。安装 ID 为工作台配置。工作台展示最后成功核对、
已采集和已发布 commit。默认五分钟核对一次，可立即核对。解析失败时重试后再准备 GitHub 批次，
预览须包含完整移除候选。相同内容没有新草稿，后台不会自动发布。

安装访问待核实或人工发现读者范围收窄时，隔离整个试点库。隔离状态保存在 PostgreSQL，检索、
调查、草稿、当前和历史原件及回滚均受约束。更新 GitHub 权限后，在工作台「重新核对权限」。
完成新快照后，由管理员核对库成员对历史资料的权限并确认恢复访问。网络、限流和不完整子树保留
上次完整快照。若子树遍历中断，重列同一 commit 的树。清单落库后的下载中断继续未完成的 blob。

**本机离线验收**

使用独立 PostgreSQL 17.12（回环 55433）、试点专用 Milvus Lite 3.2.0 和原件目录。
GitHub HTTP 合同、嵌入、重排、回答和 AI Studio 用替身。App JWT 用即时生成的 RSA 密钥
和 OpenSSL 验证。合成 Git 仓库使用固定提交、树和实际 Git blob 摘要，分支包含斜杠。
验收覆盖目录边界、同名大小写、递归和非递归树截断、租约失效续跑、强推、轮询发现漏事件、
增改删预览、并发草稿过期重算、历史原件和撤权隔离。浏览器覆盖来源录入、预览、发布、
发布后的搜索和隔离后的搜索及原件拒绝。

从知识接入 worktree 执行。全量门禁沿用 M2 的模型目录和字体。首次验收可使用下列命令
创建独立的 PostgreSQL 数据目录。复验使用同一实例时跳过 `initdb`。

```powershell
$pg = 'D:/PostgreSQL/server/bin'
$m3 = 'D:/rag/.research_tmp/m3-pg'
& "$pg/initdb.exe" -D $m3 -U m3 -A trust -E UTF8
& "$pg/pg_ctl.exe" -D $m3 -l 'D:/rag/.research_tmp/m3-pg.log' -o '-h 127.0.0.1 -p 55433' -w start
$env:ZHRAG_TEST_DATABASE_URL = 'postgresql://m3@127.0.0.1:55433/postgres'
$env:ZHRAG_PILOT_PG_BIN = $pg
$env:ZHRAG_PILOT_OPENSSL = 'D:/Git/usr/bin/openssl.exe'
$env:ZHRAG_DOCLING_MODELS = 'D:/rag/.research_tmp/m2-models'
$env:ZHRAG_TEST_CJK_FONT = 'C:/Windows/Fonts/simsun.ttc'
$env:HF_HUB_OFFLINE = '1'
$env:OMP_NUM_THREADS = '2'
$env:MKL_NUM_THREADS = '2'
$env:NO_PROXY = '127.0.0.1,localhost'
uv run --no-sync pytest tests/test_github_ingestion.py tests/test_directory_ingestion.py --durations=6
uv run --no-sync pytest
uv run --no-sync ruff check src tests scripts
uv run --no-sync ruff format --check src tests scripts
uv run --no-sync mypy
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run format:check
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:pilot -- --grep 'GitHub workbench'
npm.cmd --prefix frontend run test:pilot
```

全量 pytest 通过 1,855 项，GitHub 与目录导入专项通过 12 项。Ruff 检查及格式、mypy、前端格式、37 项前端单测和生产构建均通过。
完整 Chromium 共享试点 6 项通过（6.8 分钟），GitHub 浏览器专项也单独通过。

**真实账号待验证**

- 按试点仓库配置 GitHub App 的只读内容权限，验证实际安装令牌的仓库和权限字段、令牌刷新、
  受限目录、私有仓库的 commit 链接及强推后的本地原件。
- 从试点安装中移除仓库和撤销安装，分别记录真实 HTTP 响应、后台发现时间和访问隔离时间。
  恢复权限后核对同一范围，经过管理员确认再恢复访问。
- Webhook 取决于联调环境。当前交付的触发方式为定时核对及手动核对。后续如有公网回调，
  验证签名、delivery ID 去重及漏投后重新核对。
- M2 的真实 AI Studio 账号、样本和验收项继续使用上一节交接记录。

### M4 开发交接（2026-11-25）

分支 `codex/knowledge-ingestion`，从 M3 交接 `455fc23` 继续。实现提交 `692016e`。
迁移 007 保存飞书来源、核对租约和分页检查点、挂载、隔离状态及已发布来源收据。
`D:\rag` 的 `main` 仍在 `54c49c7`，可继续运行旧版。

**配置与运行**

- 为只含授权读者的试点库添加飞书来源。核对库成员能访问所选范围及拟保留的历史资料。
  在「资料管理 → 飞书接入」选择「Wiki 子树」或「云盘文件夹」，填写应用 ID、根 Token 和租户文档域名。
  Wiki 使用 `/wiki/` 链接里的节点 Token，云盘使用 `/drive/folder/` 链接里的文件夹 Token。
  权限检查随首次后台核对执行。工作台区分列目录、读正文或表格、下载附件和复核清单。
- 在飞书发布企业自建应用并开通 Wiki、云盘清单、文档读取、电子表格读取和附件下载所需的只读权限。
  为应用授予目标节点或文件夹以及引用对象的实际读取权。App Secret 只配置在 worker 的部署环境。
  worker 读取 `ZHRAG_FEISHU_APP_ID` 和 `ZHRAG_FEISHU_APP_SECRET`。一个 worker 环境使用一个企业自建应用，
  可服务同一应用下的多个来源。连接登记时固定应用 ID 和范围。
- 服务端沿用 `--directory-originals` 和 `--web-import-uri`。服务与 worker 使用同一目标 PostgreSQL
  和原件目录。启动服务应用迁移后，通过
  `uv run --no-sync python scripts/directory_ingestion_worker.py --originals <独立原件目录>`
  启动 worker。默认每五分钟核对，也可手动触发。工作台显示最近成功核对、已采集和已发布快照，
  管理员打开最新差异并确认发布。
- 以固定应用 ID 为租户边界，按对象类型和 Token 去重，单独保存可见挂载节点及路径。改名和移动保留对象身份。
  Wiki 快捷方式读取其挂载对象，云盘支持文件快捷方式。云盘文件夹快捷方式列为跳过。
  只剩无受支持扩展名的文件挂载时，保留已发布资料，并在清单中显示跳过原因。
  文档读取当前版本的块，抓取前后核对修订号，快照保留块结构及表格行位置。
  电子表格按工作表和 A1 范围读取格式化值，保存快照和单元格位置。
  已上传文件、文档内文件及 PNG/JPEG 图片进入共用的格式解析流程。原生快照为 JSON，
  历史引用可读取采集时的快照或附件。多维表格、旧版原生文档及其他未支持类型显示跳过原因。
  每批最多 50 份受支持资料、64 MiB。
- 列表逐页检查点写入 PostgreSQL。单个对象下载失败，已成功的对象保留在该次核对中，
  待补抓对象及失败阶段显示在工作台。文档正文分页中断时重抓该对象。
  下载完成后复列全部目录并比较挂载、路径和可用修改标识。清单完整一致才生成新待审批次及移除候选。
  游标失效、清单变化或超过 30 分钟的老检查点触发重新列目录。
- 应用停用、确认撤权或无法解释的 403/404 触发库隔离。网络和限流在原清单上重试。
  隔离期间检索、调查、当前及历史原件、发布和回滚均受约束。重新授权后点击「重新核对权限」，
  完成新清单后确认库成员仍获授权查看历史资料，再点击「确认恢复访问」。隔离前的草稿需重新准备。

**本机离线验收**

使用独立 PostgreSQL 17.12（回环 55434），各用例使用专用 Milvus Lite 3.2.0 及原件目录。
飞书 HTTP、嵌入、重排和回答由替身提供。Wiki 与云盘各经工作台登记、采集、审批和发布。
专项覆盖文档标题和表格行、电子表格坐标、二进制附件、改名和移动、多挂载、分页中断和 worker
重启、单项下载失败、正文并发编辑、完整清单后才生成移除候选，以及撤权隔离、重新授权、
人工确认恢复、历史原件和回滚。浏览器验证已发布资料可搜索，隔离后搜索和原件均拒绝。

从知识接入 worktree 执行。首次验收创建独立 PostgreSQL 数据目录，复验时已有实例可跳过创建和启动。

```powershell
$pg = 'D:/PostgreSQL/server/bin'
$m4 = 'D:/rag/.research_tmp/m4-pg'
& "$pg/initdb.exe" -D $m4 -U m4 -A trust -E UTF8
& "$pg/pg_ctl.exe" -D $m4 -l 'D:/rag/.research_tmp/m4-pg.log' -o '-h 127.0.0.1 -p 55434' -w start
$env:ZHRAG_TEST_DATABASE_URL = 'postgresql://m4@127.0.0.1:55434/postgres'
$env:ZHRAG_PILOT_PG_BIN = $pg
$env:ZHRAG_PILOT_OPENSSL = 'D:/Git/usr/bin/openssl.exe'
$env:ZHRAG_DOCLING_MODELS = 'D:/rag/.research_tmp/m2-models'
$env:ZHRAG_TEST_CJK_FONT = 'C:/Windows/Fonts/simsun.ttc'
$env:HF_HUB_OFFLINE = '1'
$env:OMP_NUM_THREADS = '2'
$env:MKL_NUM_THREADS = '2'
$env:NO_PROXY = '127.0.0.1,localhost'
uv run --no-sync pytest tests/test_feishu_ingestion.py tests/test_github_ingestion.py tests/test_directory_ingestion.py --basetemp=D:/rag/.research_tmp/m4-target-final --durations=6
uv run --no-sync pytest --basetemp=D:/rag/.research_tmp/m4-complete
uv run --no-sync ruff check src tests scripts
uv run --no-sync ruff format --check src tests scripts
uv run --no-sync mypy
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run format:check
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:pilot -- --grep 'Feishu workbench' --output D:/rag/.research_tmp/m4-pilot-target
npm.cmd --prefix frontend run test:pilot
git diff --check 455fc23
```

专项 pytest 通过 15 项，全量通过 1,858 项。Ruff 检查及格式、mypy、前端格式、37 项前端单测、
生产构建和 Git 差异检查均通过。飞书浏览器专项单独通过，完整 Chromium 共享试点通过 7 项。
全量 pytest 输出 7 条依赖弃用提示。前端构建输出 Zod 的注释位置提示。

**真实飞书账号待验证**

- 在授权的真实租户分别连接 Wiki 子树和云盘文件夹。确认租户凭据刷新、分页字段、快捷方式及链接，
  核对一篇含标题、表格和附件的飞书新版文档、含金额和日期的电子表格、PDF 或图片附件的真实快照及引用。
  用服务端接口实际要求的只读权限和资源授权复验三个阶段。可从飞书官方的
  [Wiki 子节点](https://open.feishu.cn/document/server-docs/docs/wiki-v2/space-node/list)、
  [云盘文件清单](https://open.feishu.cn/document/server-docs/docs/drive-v1/folder/list)、
  [文档块](https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document/list)、
  [电子表格范围](https://open.feishu.cn/document/server-docs/docs/sheets-v3/data-operation/reading-a-single-range)和
  [下载素材](https://open.feishu.cn/document/server-docs/docs/drive-v1/media/download)接口核对。
- 分别撤销文件、文件夹、Wiki 节点和应用的实际权限，记录错误形态、发现时间及隔离生效时间。
  重点确认供应商是否会静默隐藏失去权限的对象。此时清单缺失无法区分普通移除与撤权，
  资料负责人发现读者范围收窄时须先在工作台隔离，再核对成员和历史授权。
- 重新授权后获取新清单并人工确认恢复访问，复验允许访问的历史原件。
  飞书试点目前使用定时和手动核对。M3 的真实 GitHub App、Webhook 和 M2 的真实 AI Studio 按各自交接跟进。

### M5 开发交接（2026-11-25）

分支 `codex/knowledge-ingestion`，从 M4 交接 `00d4033` 继续，实现提交 `a51ac11`。
`D:\rag` 的 `main@54c49c7` 供旧版运行。部署、暂停写入和恢复步骤见
[内网试点与整套备份恢复](../managed-pilot-deployment.md)，验收及日常操作入口见
[试点资料负责人操作说明](../knowledge-ingestion-pilot-operations.md)。

**离线联合试点**

使用 PostgreSQL 17.12 两个独立回环实例、源和恢复端各自的 Milvus Lite 3.2.0 文件及原件目录。
Chromium 经 HTTPS 使用 `pilot-admin` 和 `pilot-b`，在同一受限知识库接入目录上传、GitHub 仓库目录和飞书 Wiki 子树。
GitHub、飞书、嵌入、重排和回答使用离线替身。重排替身基于合成证据文本匹配。
目录首批达到 50 个文件的上限，六个批次共观察 67 个文件处理结果。三个来源各完成首次发布和一次内容更新，从待审差异经管理员确认，
员工检索并打开引用。六次发布均核对版本收据和审计。解析错误使用一个故意无效的 UTF-8 文件，
工作台准备接口拒绝默认发布，经管理员明确排除后发布成功项。

| 来源 | 首批文件数 / 待审耗时 | 更新批文件数 / 待审耗时 | 解析错误 |
| --- | ---: | ---: | --- |
| 目录上传 | 50 / 17.884 秒 | 1 / 1.199 秒 | `invalid_text` 1 |
| GitHub | 2 / 2.394 秒 | 2 / 2.156 秒 | 0 |
| 飞书 Wiki | 6 / 3.978 秒 | 6 / 3.949 秒 | 0 |

表中是 M5 单独验收从创建批次或触发核对到首次读取已解析差异的墙钟时间，含上传或核对、worker 启动和排队处理。
GitHub 与飞书首批从后台开始处理已登记的任务计时。实测为合成材料单轮结果，供应商实际同步、调度等待、
OCR 错误率及生产吞吐需在业务试点继续测量。

- 管理员回滚飞书更新，员工新检索看到上一版。模拟飞书资源撤权至检索确认拒绝用时 1.078 秒。
  三条旧调查及其引用、原件下载和事件接口均返回 `403`，列表隐藏这些调查，隔离时管理员也不能回滚。
  被拒请求对嵌入、重排和回答的调用增量均为 0。
- 隔离期间停止源 Web 进程，使用 PostgreSQL 快照归档、Milvus 集合和受管原件做整包备份与恢复。
  逐表比较账号、会话、版本、审计、调查和接入队列，逐段比较向量和正文。共恢复 6 个集合、
  64 份原件（4,006 字节），包大小 7,793,537 字节，备份与恢复耗时 11.618 秒。
  把源原件目录和源 Milvus 文件移离原路径后，恢复端通过就绪检查并继续拒绝访问。
- 恢复端后台重新核对飞书权限并经管理员确认后，三条历史引用及文档视图恢复访问，下载字节与源端一致。
  管理员撤销员工库成员资格后，旧答案和引用再次返回 `403`。审计可追溯来源登记、手动核对、
  发布、回滚、发现撤权、恢复访问和成员撤权。
- 恢复预检阻挡缺失或被篡改的原件、越界键、重复键、缺少目标和目标已占用。飞书分页或下载中断时
  已落检查点的原件也进入备份，下一次核对可沿用原来的续抓状态。
- 用同一份合成快照复验 CLI 兼容路径，v1 清单配合单独恢复的原件目录成功导入 6 个集合，并按 PostgreSQL 引用校验原件。

**复验命令**

从知识接入 worktree 执行。下列命令使用本机 M2 同一套 Docling 和中文 OCR 模型。若试点实例已存在，
跳过 `initdb` 和已运行实例的启动。Playwright 需要事先安装 Chromium。

```powershell
$pg = 'D:/PostgreSQL/server/bin'
$root = 'D:/rag/.research_tmp/m5'
$run = Get-Date -Format 'yyyyMMdd-HHmmss'
New-Item -ItemType Directory -Force $root | Out-Null
foreach ($side in @('source','target')) {
    $port = if ($side -eq 'source') { 55435 } else { 55436 }
    & "$pg/initdb.exe" -D "$root/pg-$side" -U m5 -A trust -E UTF8 --no-locale
    & "$pg/pg_ctl.exe" -D "$root/pg-$side" -l "$root/pg-$side.log" -o "-h 127.0.0.1 -p $port" -w start
}
$env:ZHRAG_TEST_DATABASE_URL = 'postgresql://m5@127.0.0.1:55435/postgres'
$env:ZHRAG_PILOT_RESTORE_DATABASE_URL = 'postgresql://m5@127.0.0.1:55436/postgres'
$env:ZHRAG_PILOT_PG_BIN = $pg
$env:ZHRAG_PG_BIN = $pg
$env:ZHRAG_PILOT_OPENSSL = 'D:/Git/usr/bin/openssl.exe'
$env:ZHRAG_DOCLING_MODELS = 'D:/rag/.research_tmp/m2-models'
$env:ZHRAG_TEST_CJK_FONT = 'C:/Windows/Fonts/simsun.ttc'
$env:HF_HUB_OFFLINE = '1'
$env:OMP_NUM_THREADS = '2'
$env:MKL_NUM_THREADS = '2'
$env:NO_PROXY = '127.0.0.1,localhost'
uv run --no-sync pytest tests/test_deployment_backup.py tests/test_feishu_ingestion.py tests/test_github_ingestion.py tests/test_directory_ingestion.py --basetemp="$root/target-$run" --durations=6
uv run --no-sync pytest --basetemp="$root/backend-$run"
uv run --no-sync ruff check src tests scripts
uv run --no-sync ruff format --check src tests scripts
uv run --no-sync mypy
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run format:check
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run test:e2e -- --output "$root/e2e-$run"
npm.cmd --prefix frontend run test:persistence -- --output "$root/persistence-$run"
npm.cmd --prefix frontend run test:pilot -- --grep 'M5 joint intake' --output "$root/joint-$run"
npm.cmd --prefix frontend run test:pilot -- --output "$root/pilot-$run"
git diff --check 00d4033
```

专项 pytest 23 项及全量 pytest 1,864 项通过，Ruff 检查及格式、mypy、Git diff 检查、
前端 37 项单测、格式和构建通过。浏览器 E2E 53 项及持久化 2 项通过，
持久化配置跳过 7 项专属共享试点的用例。M5 单独验收及完整共享试点 均通过，完整共享试点 8 项，用时 8.6 分钟。
联合用例在标准输出和 Playwright 的 `m5-metrics` 附件报告聚合数值。原件和备份产物留在 Git 忽略的验收输出目录。

**真实账号与部署环境待验证**

本次环境缺少三个外部服务的真实账号凭据，且未提供 GitHub 可达回调或独立 Milvus Standalone 试点配置。下列项目保留给真实试点。

| 项目 | 真实试点复验 |
| --- | --- |
| 飞书 | 按 M4 交接，用已发布自建应用验证真实 Wiki 与云盘，覆盖应用和资源权限、令牌刷新、正文/表格/附件、移动与撤权。特别记录应用是否收到可区分于移除的错误、人工隔离及授权恢复延迟。 |
| GitHub App | 按 M3 交接，用获准的私有仓库验证令牌权限与刷新、指定路径、固定 commit 链接、漏事件后的轮询和移除仓库或安装后的隔离。 |
| GitHub Webhook | 当前入口为手动和定时核对。如果试点提供可达回调并接入 webhook，需验签、校验 delivery ID 去重、复验乱序和漏投后收敛。 |
| AI Studio | 按 M2 交接，用获准外发的中文截图、拍摄通知及表格图片验证任务续查、额度、金额、单位、日期、否定词、布局及原图引用。 |
| 业务样本与部署形态 | 让资料负责人抽查真实 PDF、DOCX、XLSX 和图片。记录实际规模、耗时、解析错误和内存峰值。按内网部署指南在试点的两套 Milvus Standalone 上复演完整恢复。 |

### M5 真实联调续接（2026-11-25）

从交接提交 `73d75fd` 开始，知识接入 worktree 位于 `codex/knowledge-ingestion`，
起始工作区干净。`D:/rag` 的 `main@54c49c7` 仍供旧版运行。

#### 独立 Milvus Standalone 整包恢复通过

在本机 Ubuntu-24.04 WSL2 用现有 Compose 配置启动两套 Milvus Standalone 2.6.7，
分别使用独立容器、数据卷和端口。Windows 侧使用两个独立的 PostgreSQL 17.12 实例。
四份 `milvus://pilot` 配置将源、恢复端分别指向各自的读写身份。
Chromium 经回环 HTTPS 运行既有 M5 联合用例。资料为合成样本，GitHub、飞书、嵌入、
重排和回答继续使用 M5 离线替身。

| 指标 | Standalone 实测 |
| --- | --- |
| 备份及恢复 | 18.727 秒，整包 7,790,544 字节 |
| 恢复内容 | 6 个 Milvus 集合逐段校验，64 份原件共 4,006 字节，恢复后逐表比对 PostgreSQL |
| 管理员发布 | 目录、GitHub 替身和飞书 Wiki 替身各发布两版，共 6 次，核对发布收据及审计 |
| 待审耗时 | 目录首批 / 更新为 13.219 / 1.158 秒，GitHub 替身为 1.770 / 1.697 秒，飞书 Wiki 替身为 2.574 / 2.443 秒。6 批共 67 个处理结果，预置 `invalid_text` 1 次 |
| 撤权及恢复 | 模拟飞书撤权到首次检索拒绝 1.011 秒。恢复后 3 条旧调查的引用、原件和事件端点继续返回 `403`。重新核对且经管理员确认后，3 条旧引用及原件返回 `200`，下载字节与源端一致。撤销员工库成员资格后，旧引用及原件再次返回 `403`，被拒请求的嵌入、重排和回答调用增量为 0 |

备份前停止源 Web，恢复后移动源原件目录再启动恢复端。源 Milvus 仍在线，
恢复服务的连接配置指向独立的目标 Milvus。源端只读身份的写入探针被 Milvus 拒绝。
本轮独立验收 1 项通过，用时 2.1 分钟。本机聚合报告见
`D:/rag/.research_tmp/m5-standalone/joint-20261125-211545/` 中的 `recovery-metrics.json`
及用例的 `m5-metrics` 输出。试点业务数据、外部供应商同步及正式环境切换待实测。

从知识接入 worktree 复验。按[部署指南](../managed-pilot-deployment.md#联合验收)准备
两个可丢弃的 PostgreSQL 实例、两个独立 Milvus Standalone 及四份 Milvus 配置。
配置的读写身份经 `scripts/configure_milvus_roles.py` 建立，令牌从服务端环境读取。
本机源、目标的 PostgreSQL 端口为 `55447`、`55448`，Milvus 端口为 `19589`、`19590`。
在 Windows 从 WSL2 访问 Docker 时，验收全程保持一个前台 WSL 会话，使用 Windows
回环地址探测两端的健康端口。将 `ZHRAG_TEST_DATABASE_URL` 和 `ZHRAG_PILOT_RESTORE_DATABASE_URL` 分别设为两套独立测试实例的连接配置，
沿用上节 PostgreSQL 客户端、OpenSSL 和本地模型环境设置。

```powershell
$profiles = '<四份 Milvus 配置所在目录>'
$env:ZHRAG_PILOT_MILVUS_SOURCE_READER = Join-Path $profiles 'SOURCE-READER.json'
$env:ZHRAG_PILOT_MILVUS_SOURCE_WRITER = Join-Path $profiles 'SOURCE-WRITER.json'
$env:ZHRAG_PILOT_MILVUS_TARGET_READER = Join-Path $profiles 'TARGET-READER.json'
$env:ZHRAG_PILOT_MILVUS_TARGET_WRITER = Join-Path $profiles 'TARGET-WRITER.json'
$run = Get-Date -Format 'yyyyMMdd-HHmmss'
npm.cmd --prefix frontend run test:pilot -- --grep 'M5 joint intake' --output "D:/rag/.research_tmp/m5-standalone/joint-$run"
git diff --check 73d75fd
```

#### 外部来源待验证

检查了当前进程及本机用户、机器环境中的试点配置，并对 `D:/rag/.env` 仅核对变量名。
旧版配置有 embedding、rerank 和 LLM 参数。现有知识接入 worktree 缺少飞书、GitHub App
和 AI Studio 的 worker 凭据，未发现外部来源试点连接配置或已部署的 GitHub 回调。以下来源的真实
远端版本、延迟、解析错误、发布、员工引用与撤权结果均待测。

| 项目 | 仍需提供 | 到位后复验 |
| --- | --- | --- |
| 飞书 Wiki | 已发布自建应用的 `ZHRAG_FEISHU_APP_ID`、`ZHRAG_FEISHU_APP_SECRET`，获准测试的 Wiki 子树、文档域名与资源读权限 | 首次发布后，由资料负责人修改正文或移动节点，检查租户令牌刷新、分页、块和挂载。撤销节点与应用访问，记录显式错误或静默缺失，以及隔离和恢复访问结果。 |
| 飞书云盘 | 同一应用对获准云盘文件夹、电子表格和附件的实际读权限，以及云盘文件夹 Token | 首次发布后修改表格并移动或替换一份附件。在更新差异核对金额、日期和附件原件；分别撤销文件及文件夹的读取许可，复验历史引用与重新授权。 |
| GitHub App | `ZHRAG_GITHUB_APP_ID`、部署私钥文件 `ZHRAG_GITHUB_PRIVATE_KEY_FILE`、只读应用安装 ID，以及获准改动的私有仓库、分支、目录 | 由仓库维护者推送一次改动，验证定时核对、安装令牌刷新、目录边界和固定 commit 引用。再按 M3 验证强推、仓库移除、安装撤销和重新授权。 |
| GitHub Webhook | 可达 HTTPS 回调、已部署的接收端、签名密钥与应用事件配置 | 先按 M3 验证定时核对。接入后验签、按 delivery ID 去重，并补测乱序或漏投后核对分支头的结果。 |
| AI Studio | `PADDLEOCR_ACCESS_TOKEN`、已单独批准外发的中文截图、拍摄通知和表格图片、目标库和正数日预算 | 为该库设置 `--paddle-library`、`--paddle-daily-budget`。通过目录入口在同一路径首次上传并更新图片，复验已提交任务重启后续查、布局、金额、单位、日期、否定词、原图及成员撤权。 |

凭据由运维注入服务端。试点 Web 与 worker 使用相同 PostgreSQL 和原件目录。
[/readyz 对应的启动和部署参数](../managed-pilot-deployment.md#知识接入部署)及
[资料负责人的发布、引用和撤权步骤](../knowledge-ingestion-pilot-operations.md)沿用 M5。
账号与库就绪后，在该部署环境使用以下命令启动独立 worker，图片预算以实际批准值为准。

```powershell
$python = '.venv/Scripts/python.exe'
& $python scripts/directory_ingestion_worker.py --originals $originals
# AI Studio 测试库为同一个 worker 增加参数，按实际配置赋值。
& $python scripts/directory_ingestion_worker.py --originals $originals --paddle-library $imageLibrary --paddle-daily-budget $imageBudget
```

每个来源保留一次真实首发及一次真实更新。记录源端变更 UTC 时间、工作台首次呈现待审
差异的 UTC 时间和两者差值，区分手动触发和定时等待。记录 GitHub SHA、飞书快照修订，
或图片修订与 OCR 任务状态，以及库版本、发布收据、解析错误分类和处理结果。
再用试点员工账户打开更新后的引用和旧原件，记录撤权动作、发现时间及首次拒绝时间。
业务 PDF、DOCX、XLSX 样本的准确性和内存峰值仍由资料负责人协同抽查。

#### 从 `979343f` 续接的真实联调检查（2026-11-25）

起始 `codex/knowledge-ingestion@979343f` 工作区干净。`D:/rag` 仍在
`main@54c49c7`，供旧版运行。本轮先核对了可见的本机进程、已知回环端口、试点目录、
当前进程及 Windows 用户和机器环境、worktree 和旧版 `.env` 中的相关变量。记录仅含配置状态。

| 检查项 | 本轮状态 | 责任人及待补条件 |
| --- | --- | --- |
| 试点 Web、存储、账号 | 未发现运行中的接入 Web 或对应的 HTTPS 入口配置。上轮 Standalone 使用的 PostgreSQL 与 Milvus 端口无监听，WSL 无运行中的发行版。上轮的 Standalone 连接配置及恢复报告仍在本机，属于合成验收环境。试点 PostgreSQL、Milvus 读写配置、原件目录、受限库及管理员和员工授权均待确认。 | 运维提供试点入口和服务端存储配置，知识库管理员启用两个试点账号、创建目标库并授权。在试点确认 `/readyz` 为 `200`。 |
| 接入 worker、解析和模型端点 | 未发现运行中的接入 worker 或试点 worker 配置。本机有既有 Docling 模型目录；旧版 `.env` 有嵌入、重排、回答配置项。试点采用的模型端点、业务资料发送授权和 worker 共用的数据库及原件目录均待确认。 | 运维按部署指南配置 Web 和 worker，资料负责人确认业务资料可发送到试点端点，图片另行审批。 |

本轮对真实外部来源执行首发 0 次、更新 0 次，未向供应商发送请求。四个来源的远端版本、源端变更时间、
首次待审时间、解析错误、发布版本、员工引用及原件、撤权发现及生效均未实测。

| 来源 | 本轮未就绪的条件与责任人 | 到位后的复验 |
| --- | --- | --- |
| 飞书 Wiki | 运维部署已发布自建应用的 `ZHRAG_FEISHU_APP_ID` 与 `ZHRAG_FEISHU_APP_SECRET`。飞书租户管理员和资料负责人确认获准的子树、租户文档域名、应用与资源读权限，并准备可改动的含标题、表格和附件的新版文档。 | 首发后修改正文或移动一个获准节点，核对令牌刷新、子节点分页、挂载位置、文档块和附件快照。分别撤销节点及应用访问，记录显式错误或清单静默缺失。完成隔离、重新核对和管理员恢复后，再打开旧原件。 |
| 飞书云盘 | 运维部署同一应用凭据。飞书租户管理员和资料负责人提供已授权的试点文件夹及文档域名，确认应用能读电子表格与下载附件，并准备获准改动的表格和 PDF 或图片。 | 首发后更新含金额和日期的表格并移动或替换附件，核对文件分页、快捷方式、解析结果和原件。逐项撤销文件和文件夹读权限，记录错误或静默缺失、访问隔离和重新授权后的历史引用。 |
| GitHub App | 运维部署 `ZHRAG_GITHUB_APP_ID` 和 `ZHRAG_GITHUB_PRIVATE_KEY_FILE`。GitHub 安装管理员和仓库维护者确认应用的只读内容权限、安装 ID 和获准修改的私有仓库、分支、目录。 | 手动核对首发后由维护者推送改动，等定时核对显示待审。核对安装令牌范围和刷新、目录边界及固定 commit 链接。获准强推后检查本地历史原件，再分别移除仓库和撤销安装，记录实际 HTTP 结果、隔离及重新授权。 |
| GitHub Webhook | 本分支仍用手动和定时核对。运维和接收端维护者准备 GitHub 可达的 HTTPS 回调、已部署接收端和签名密钥；GitHub 安装管理员配置订阅事件。 | 先按 M3 验证轮询。接收端就绪后验证合法签名、错误签名拒绝、同一 delivery ID 去重、乱序和漏投后按分支头收敛。 |
| AI Studio | 运维部署 `PADDLEOCR_ACCESS_TOKEN`，为已批准的库设置 `--paddle-library` 和正数 `--paddle-daily-budget`。资料负责人提供明确获准外发的中文截图、拍摄通知、表格图片及各自更新样本。 | 在同一目录来源和相对路径首次上传并更新，记录图片修订和对应 OCR 任务。重启 worker 后续查同一已提交任务，核对额度、返回地址与布局、金额、单位、日期、否定词及行列。发布后用员工验证原图，撤销库成员权限并记录审计及首次拒绝。 |

业务 PDF、DOCX、XLSX 和图片的准确性、解析耗时与内存峰值也待资料负责人提供获准样本后抽查。

在已获准的试点部署中，从本 worktree 按[接入部署步骤](../managed-pilot-deployment.md#知识接入部署)
完成迁移 001–007 和服务配置。Web 与浏览器同机时，可将服务绑定到
`127.0.0.1`，并用 `http://127.0.0.1:8000` 同时作为 `--origin` 和 `$pilotOrigin`。
供其他机器访问的正式试点按部署指南配置 HTTPS，并将 `$pilotOrigin` 设为该入口。
将 `$originals` 设为 Web
和 worker 共用的原件目录。由运维将凭据注入服务端，再在独立进程启动 worker。OCR 试点的
`$imageLibrary` 和 `$imageBudget` 填批准的库及日预算。

```powershell
(Invoke-WebRequest -Uri "$($pilotOrigin.TrimEnd('/'))/readyz" -TimeoutSec 10).StatusCode
.\.venv\Scripts\python.exe scripts/directory_ingestion_worker.py --originals $originals
# 对获准外发的库，用下列命令替代上一条启动同一个 worker。
.\.venv\Scripts\python.exe scripts/directory_ingestion_worker.py --originals $originals --paddle-library $imageLibrary --paddle-daily-budget $imageBudget
```

按[资料负责人操作说明](../knowledge-ingestion-pilot-operations.md)在工作台登记来源并完成首发和更新。
每轮在受控报告中记下源端修订（GitHub commit SHA、飞书快照修订或图片修订和 OCR 任务状态）、
源端变更 UTC 时间、首次显示待审差异的 UTC 时间、两者差值和触发方式、处理数量及解析错误分类、
管理员发布版本和收据、员工更新后引用和旧原件的访问结果。照片或图片用源文件变更时间，另记上传时间。
撤权时记录动作、后台首次发现或人工发现的 UTC 时间、首次拒绝检索及旧引用和原件的 UTC 时间及状态。
重新开放前由管理员核对历史授权并确认恢复。任一来源条件齐备后可先独立复验。

本轮只更新交接，沿用上节 M5 离线联合验收和独立 Milvus Standalone 恢复证据。
恢复端已验证 3 条旧引用和字节一致的原件，撤销员工库成员资格后返回 `403`。可用下列命令复跑本轮门禁。

```powershell
# 沿用上文 M5 复验的 $root、$run、离线模型设置和独立回环测试 PostgreSQL。
$pytestTemp = Join-Path $root "live-preflight-$run"
.\.venv\Scripts\python.exe -m pytest --basetemp=$pytestTemp
.\.venv\Scripts\ruff.exe check src tests scripts
.\.venv\Scripts\ruff.exe format --check src tests scripts
.\.venv\Scripts\mypy.exe
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run format:check
npm.cmd --prefix frontend run build
git diff --check 979343f HEAD
git log -1 --format=%H -- docs/knowledge-ingestion-plan.md
```

全量 pytest 通过 1,864 项（169.88 秒，7 条依赖弃用提示）。Ruff 检查和格式、mypy、前端 37 项单测、
前端格式及生产构建通过。构建仍有 Zod 注释位置提示。临时 PostgreSQL 在测试结束后已停止。

#### 本机 HTTP 试点已启动（2026-11-25）

从 `c7f2a77` 在知识接入 worktree 启动本机工作台。Web 仅监听回环，入口为
`http://127.0.0.1:8000/workbench/`。独立 PostgreSQL、Milvus Lite 和受管原件目录位于
本 worktree 的 `indexes/m5-local-pilot/`。Web 和导入 worker 使用同一数据库及原件目录。
Web 沿用本机既有模型配置，启动和复查仅访问本机。试点账号的登录信息保存在本机，
验收文档仅记录配置状态。

- `/readyz` 和工作台均返回 `200`。`m5-admin` 与 `m5-employee` 均可登录并看到受限库
  `m5-pilot`。同一个接入清单接口对管理员返回 `200`，对员工返回 `403`。
- 确认独立 worker 在运行，可打开本机 Milvus Lite 并列出集合。当前库为空，接入清单有
  0 个目录来源、0 个批次、0 个 GitHub 来源和 0 个飞书来源。
- 当前可用环境仍缺飞书、GitHub App、AI Studio 凭据和获准来源范围及样本。运维为
  同一试点 worker 配置对应来源的凭据后重启，资料负责人按上表确认资源和样本，再从
  `m5-pilot` 登记来源并做真实首发与更新。Webhook 仍按 M3 单独准备接收端。

```powershell
(Invoke-WebRequest -Uri 'http://127.0.0.1:8000/readyz' -TimeoutSec 10).StatusCode
git diff --check c7f2a77 HEAD
git log -1 --format=%H -- docs/knowledge-ingestion-plan.md
```

本轮复跑本机就绪检查、两个角色的登录和接入权限、Milvus Lite 打开检查及 Git 差异检查。
应用与测试代码沿用已通过门禁的版本。正式试点和真实外部来源验收待继续。

#### 飞书应用凭据已验证（2026-11-25）

为本机试点创建了飞书自建应用 `EvidenceRAG 试点`。用户在本机 PowerShell 的隐藏输入提示中
配置密钥，飞书租户令牌请求成功。凭据通过进程环境传给接入 worker，本次配置脚本不写入密钥。
复查本机 `/readyz` 返回 `200`，独立接入 worker 正在运行，启动错误日志为空。

真实云盘验收还需确认应用权限和发布状态，并取得已授权给该应用的测试文件夹及可修改文档。
租户令牌成功只验证了应用凭据。需用文件夹和文档接口实测应用权限及资源读取，再进行首发和更新。

#### 飞书应用 1.0.0 发布及授权前准备（2026-11-25）

飞书开放平台显示 `EvidenceRAG 试点` 的 1.0.0 已发布并启用，版本可用范围为「选定成员」。
权限清单显示 `drive:drive:readonly` 和 `docx:document:readonly`。已启用机器人供专用测试群使用。
本机复查 `/readyz` 为 `200`，飞书接入 worker 在运行，启动错误日志为空。
试点管理员和员工登录均为 `200`。管理员访问接入清单为 `200`，飞书来源数为 0。
员工访问同一管理接口为 `403`。

- 云盘已通过首页「New → Folder」创建专用文件夹。已在其中新建一篇合成文档，并核对标题和正文。
  在测试文件夹的「Share」面板可搜索到同名试点应用，可选权限为「Can view」。
  提交资源授权待用户确认。授权后通过真实接口核对文件夹清单和文档正文，确认共享对应用身份生效。
  再补含金额和日期的表格及可下载的附件，用真实返回值确认表格与附件权限。
- Wiki 仍需要获准测试的子树及应用访问权限。由飞书租户管理员和资料负责人确认后独立复验。
- 云盘与 Wiki 的真实首发和更新均为 0 次，远端修订、待审延迟、解析错误、发布版本、员工引用和原件、
  以及撤权发现和生效均待实测。

从原来的知识接入 worktree 复查本机健康状态。在工作台的「资料管理」中为 `m5-pilot` 登记飞书来源，
填写应用 ID、云盘文件夹 Token 和租户文档域名。点「立即核对」，从待审差异确认首批快照并发布。
在同一文档上修改后等一次定时核对，记录源端变更和待审首次出现的 UTC 时间，按上文流程发布第二版，
用员工账号打开新引用和旧原件，再撤销测试资源权限并复验工作台隔离和历史访问。

```powershell
(Invoke-WebRequest -Uri 'http://127.0.0.1:8000/readyz' -NoProxy -TimeoutSec 10).StatusCode
git diff --check 0636476
git log -1 --format=%H -- docs/knowledge-ingestion-plan.md
```

应用与测试代码沿用上轮版本。用上文回环 PostgreSQL、离线模型及门禁命令复查。
全量 pytest 通过 1,863 项，跳过未配置 OpenSSL 的临时密钥签名测试。
设置 `ZHRAG_PILOT_OPENSSL` 后单独补跑 `tests/test_github_ingestion.py::test_jwt_signed_with_ephemeral_key`，通过 1 项。
Ruff 检查及格式、mypy、前端 37 项单测、格式与生产构建均通过。Git 差异检查通过。
临时测试 PostgreSQL 已停止。此前 M5 联合验收和独立 Standalone 恢复结果继续沿用。

#### 飞书云盘合成文档真实联调（2026-11-25）

用户确认后，在专用测试文件夹的共享面板把 `EvidenceRAG 试点` 加为「Can view」。
同一个应用能够列出文件夹并读取新版文档正文。样本由本轮生成，文件夹内只有一篇合成文档。
联调前本机试点 PostgreSQL 因 Windows 内存不足退出，工作台登录返回 `503`。
用原数据目录和端口重启 PostgreSQL，将 `shared_buffers` 设为 `32MB`、
`max_connections` 设为 `30`，原 Web 和 worker 继续运行，`/readyz` 恢复为 `200`。

| 检查 | 首发 | 更新 |
| --- | --- | --- |
| 飞书文档修订与采集快照 | 修订 6，`11a55de6f41b378c143ba11cdd76f2e1e77c737d22b475301d315f7f4eee5e22` | 修订 7，`02475a26d5c8424f0a4b757adcf667df7ee358fbd93356fa872342231af6a591` |
| 源端变更 UTC | 首次编辑的准确时刻未取得。手动核对请求时间为 16:44:31.946 | 飞书编辑动作在 16:56:59.348 至 16:57:20.778 之间完成。服务商的单点修改时间未取得 |
| 工作台待审 UTC | 批次在 16:44:40.482 入库，接入清单在 16:44:40.794 首次被轮询读到，距手动请求 8.848 秒 | 由定时核对发现。批次在 17:00:08.016 入库，接入清单在 17:00:50.640 首次被轮询读到。距编辑动作约 210–231 秒 |
| 解析与原件 | 1 份文档就绪，0 解析错误、0 跳过。样本文字与 722 字节原件一致 | 1 份文档就绪，0 解析错误、0 跳过。更新文字与 788 字节原件一致，管理员复查首版原件的 SHA-256 未变 |
| 管理员发布 | 16:46:35.930，`import-c3bbd6c821a8afba8f456a5a7fa2cc86`，代次 1 | 17:10:54.223，`import-962c528bebc868842655ba51365b5171`，代次 2 |

工作台时间取同一管理界面的接入清单接口，未测页面首次渲染。员工检索两版均返回 `200`
并命中对应正文。两次首版调查因 `no_read_evidence` 未产出引用，第二版首次调查返回
`generation_timeout`。改用明确要求先检索、再打开原文段落的提问后，两版均生成有效的保存调查及引用。
为生成首版的历史引用，临时回滚到首版，创建锁定首版的员工调查后立即切回第二版。
当前发布仍为第二版，登记代次为 5。两条完成调查的引用、原文页及原件均返回 `200`，
下载原件与各自采集快照的 SHA-256 一致。

- **撤销文件夹授权**。飞书移除应用读取权限的操作在 17:26:33.271 至 17:27:01.486 UTC 完成。
  17:28:45.419 手动核对。17:28:47.934，worker 在列目录时判定 `feishu_access_unverified`，
  自动隔离试点库，距手动核对约 2.515 秒。17:28:50.238 起，员工检索及两版保存调查
  均返回 `403`。单文件撤权仍待补测。
- **重新授权**。给同一应用恢复同一文件夹只读权限，17:35:56.648 UTC 手动复查。
  首次遇到 `feishu_network`，worker 自动重试，于 17:37:08.207 核对完成，快照与已发布第二版一致。
  管理员在 17:38:18.206 确认恢复访问。员工复测检索及两版保存调查均返回 `200`，检索命中更新正文。
- **撤销试点员工成员资格**。管理员请求在 17:45:31.522 UTC 返回 `204`。截至 17:45:32.530，
  两版有效调查、引用、原文页和原件下载均返回 `403`。恢复成员资格后在 17:45:33.996 前
  同一组接口均恢复为 `200`，两份下载仍和各自版本字节一致。

**复验**。保留已经登记的云盘来源，按[试点资料负责人操作说明](../knowledge-ingestion-pilot-operations.md)
在工作台核对差异、准备和发布。复验撤权时只移除该合成文件夹对试点应用的授权，
点「立即核对」，对照接入状态和员工会话，再重新授权、核对并确认恢复。
从本 worktree 执行下列只读检查。时间统一按 UTC 查询，凭据沿用本机配置。

```powershell
(Invoke-WebRequest -Uri 'http://127.0.0.1:8000/readyz' -NoProxy -TimeoutSec 10).StatusCode
$pilot = Get-Content -LiteralPath 'indexes/m5-local-pilot/runtime.json' -Raw -Encoding utf8 | ConvertFrom-Json
$sql = "SET TIME ZONE 'UTC'; SELECT occurred_at, action, result FROM audit_events WHERE library_id='m5-pilot' AND (action LIKE 'feishu.source.%' OR result='denied') ORDER BY id;"
& 'D:/PostgreSQL/server/bin/psql.exe' -X --no-password "--dbname=$($pilot.database_url)" -c $sql
git diff --check 979343f HEAD
git log -1 --format=%H -- docs/knowledge-ingestion-plan.md
```

由资料负责人准备获准的表格与附件，再按 M4 复验云盘文件清单、单文件撤权、表格金额日期与附件下载。
Wiki 子树、GitHub App 与 Webhook、AI Studio 的待补条件和责任人仍见本节上方列表。
本轮应用与测试代码沿用原版本。用独立临时 PostgreSQL、离线模型和 OpenSSL 重跑全部后端用例，
1,864 项通过。Ruff 检查及格式、mypy、前端 37 项单测、格式和生产构建均通过。
临时测试数据库已停止，保留试点服务并沿用此前 M5 离线联合验收及独立恢复记录。

## 实施参考

- 飞桨官方接口提供 Token、文档解析模型及结果字段说明。WeKnora 的固定版本实现可用于核对云任务的提交、轮询和结果下载。[PaddleOCR 官方 API](https://www.paddleocr.ai/latest/en/version3.x/inference_deployment/serving/paddleocr_official_api/cli.html) · [WeKnora v0.9.1 云解析适配](https://github.com/Tencent/WeKnora/blob/v0.9.1/internal/infrastructure/docparser/paddleocr_vl_cloud_converter.go)
- 解析格式和公式缓存以项目文档为准。[Docling 格式](https://docling-project.github.io/docling/usage/supported_formats/) · [openpyxl 读取工作簿](https://openpyxl.readthedocs.io/en/stable/tutorial.html)
- GitHub 接口的安装身份、树截断及失败投递说明。[安装令牌](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) · [Git Trees](https://docs.github.com/en/rest/git/trees) · [Webhook 失败投递](https://docs.github.com/en/webhooks/using-webhooks/handling-failed-webhook-deliveries)
- 飞书目录节点和内容对象的授权、标识及读取方式。[云文档概述](https://open.feishu.cn/document/server-docs/docs/docs-overview) · [获取子节点列表](https://open.feishu.cn/document/server-docs/docs/wiki-v2/space-node/list) · [获取文档所有块](https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document/list)

#### M5 真实来源续验（2026-11-25）

从 `0440c31` 续接 `codex/knowledge-ingestion`。起始工作树干净，沿用已运行的
`m5-pilot`、已登记的云盘来源和已发布的飞书应用。`D:/rag` 的 `main` 仍在 `54c49c7`。

**本机实测**

- `18:49:47.264 UTC`，`/readyz` 返回 `200`。独立接入 worker 在运行，云盘
  按 300 秒周期核对。工作台随后读到最近成功核对时间 `18:49:55.182 UTC`，
  来源无错误、未隔离。应用凭据在运行中的 worker 中可用。
- `18:50:43.368 UTC` 完成复查。管理员和员工登录均为 `200`，读取接入清单分别为 `200`
  和 `403`。清单有 1 个云盘来源、0 个 Wiki 来源和 0 个 GitHub 来源。云盘最近采集快照与
  已发布快照一致，当前版本 `import-962c528bebc868842655ba51365b5171`，发布代次 5。
- 复用两条已保存的员工调查。修订 6（`import-c3bbd6c821a8afba8f456a5a7fa2cc86`）
  和修订 7（`import-962c528bebc868842655ba51365b5171`）的调查、引用、原文页和
  下载均返回 `200`。下载分别为 722 和 788 字节，SHA-256 与各自发布收据关联的采集原件相等。
  两份下载用匿名会话均返回 `401`。本次读取本机 API，时间为检查完成时间。
- 本机批次只有 `feishu_docx`，三次采集各 1 份且均已就绪，其中一次是恢复权限后的重复快照。
  本轮新增首发、更新、解析样本和撤权计时均为 0。上节的远端变更、待审、发布及撤权实测继续有效。
- `18:57:15.577 UTC`，工作台手动核对返回 `204`，worker 于 `18:57:22.973 UTC` 完成。
  `18:57:23.837 UTC` 首次读到已完成状态。清单为 1 份已就绪且无变化的文档，0 跳过、
  0 移除。采集快照仍与发布一致，尚未出现表格和附件待审批次。

**仍需完成的真实验收**

| 项目 | 条件与负责人 | 到位后复验 |
| --- | --- | --- |
| 飞书云盘表格和附件 | 浏览器自动审查拦截云盘首页，理由是可能展示专用测试夹之外的私人文件。自动审查也拦截从本机配置提取直达地址。资料负责人在已登录的飞书中打开「EvidenceRAG 测试资料」，创建合成原生表格并上传本机首版 PDF。飞书管理员核对已发布应用的表格读取和附件下载权限，资源读取沿用原应用。 | 复用工作台中的云盘来源。点「立即核对」，分别核对表格单元格中的金额、单位、日期及 PDF 页码和下载摘要。首发后修改同一张表，替换 PDF；如附件用移动来变更路径，记录对象身份及变更方式。第二轮再采集、审阅、发布，用员工会话打开新旧引用及原件。 |
| 飞书云盘单文件撤权 | 资料负责人选择已发布的合成文件，对现有应用撤销该文件的有效读权限，保留文件夹授权及另一个对照文件。若云盘只能将对象移出，记录为移出，单文件撤权继续待测。 | 撤权前保存两版员工引用和下载摘要。记源端操作 UTC 范围，点「立即核对」。比较显式错误与清单缺失。若静默缺失，立即人工隔离，分别记录缺失发现和隔离生效时间。核对员工旧调查、引用、原文页和下载的 HTTP 状态。恢复该文件授权后重新核对，管理员确认历史权限后恢复访问并比对原件。 |
| 飞书 Wiki | 本机未登记 Wiki。飞书租户管理员和资料负责人提供获准测试的子树、应用对节点及对象的读取权限及可编辑合成样本，并核对 Wiki 只读应用权限。 | 用同一应用在 `m5-pilot` 新登记 Wiki，首发后编辑正文或移动节点再更新。核对快照、块和挂载、员工引用及原件。按 M4 记录节点和应用撤权的供应商表现、隔离与恢复。 |
| GitHub App | 本机未登记 GitHub 来源。检查当前 shell、用户和机器环境及旧版 `.env`，均未发现 App ID 和 PEM 路径配置。运维注入凭据，GitHub 安装管理员提供只读安装和获准私有仓库、分支、目录，仓库维护者准备一次测试提交。 | 先从工作台验手动首发、定时更新和固定 commit 引用，再按 M3 核对刷新、目录边界、仓库或安装撤销与恢复。 |
| GitHub Webhook | 未发现接收端部署或签名配置。运维及接收端维护者提供 GitHub 可达的 HTTPS 入口、接收端和签名密钥，GitHub 安装管理员配置事件。 | 条件齐备后复验合法签名、拒绝错误签名、重复 delivery、乱序和漏投。GitHub App 轮询可独立验收。 |
| AI Studio | 当前 worker 未按库启用 OCR。检查当前 shell、用户和机器环境及旧版 `.env`，未发现 Access Token。运维在 worker 配置令牌和库日预算，资料负责人提供获准外发的合成截图、拍摄件及表格图片。 | 在同一目录来源上传首版并更新，按 M2 核对真实任务 ID 和重启续查、额度、字段和布局、金额日期和否定词、员工新旧原图引用。 |

合成附件两版已在本机准备并检查页面及提取文本。文件位于 Git 忽略目录
`D:/rag/.research_tmp/m5-live-drive-samples/output/pdf/v1/` 和 `v2/`，同名
`EvidenceRAG-M5-attachment.pdf`，各 1 页、1,773 字节。可以先上传 v1，首发后再使用 v2。
表格首版可用 `619.50 CNY` 和 `2026-12-01`，更新改为 `742.80 CNY` 和 `2026-12-08`。
日期按日期单元格设置，金额按数字格式设置并保留单位列。

| 本机 PDF | SHA-256 |
| --- | --- |
| v1 | `7a19d65951b8af7e4b5ff6762200c728803bd5d7d1b608b775b711358a7dc1cc` |
| v2 | `571d41340bc5e2998ce06dce3d1882f4425056ccf7507406292478f161bab3ad` |

**复验**

从知识接入 worktree 执行下列只读检查。新样本按[试点资料负责人操作说明](../knowledge-ingestion-pilot-operations.md)
在工作台核对。每轮记远端修订、源端变更 UTC、首次看到已解析待审的 UTC、解析数和错误、发布版本与收据，
以及员工引用和原件状态。源端没有准确时间时记操作起止和首次观测时间。批次入库时间和工作台首次观测时间分别记录。

```powershell
(Invoke-WebRequest -Uri 'http://127.0.0.1:8000/readyz' -NoProxy -TimeoutSec 10).StatusCode
$pilot = Get-Content -LiteralPath 'indexes/m5-local-pilot/runtime.json' -Raw -Encoding utf8 | ConvertFrom-Json
$sql = @"
SET TIME ZONE 'UTC';
SELECT kind, last_checked, interval_seconds, error, error_step, isolated
FROM feishu_sources WHERE library_id='m5-pilot';
SELECT b.remote_kind, b.remote_commit, b.created_at, f.remote_format, f.status, count(*)
FROM directory_batches b JOIN directory_files f ON (f.library_id,f.batch_id)=(b.library_id,b.id)
WHERE b.library_id='m5-pilot' GROUP BY 1,2,3,4,5 ORDER BY 3;
SELECT active_release, release_generation FROM libraries WHERE id='m5-pilot';
SELECT occurred_at, action, result FROM audit_events
WHERE library_id='m5-pilot' AND (action LIKE 'feishu.source.%' OR result='denied') ORDER BY id;
"@
& 'D:/PostgreSQL/server/bin/psql.exe' -X --no-password "--dbname=$($pilot.database_url)" -c $sql
Get-FileHash -Algorithm SHA256 'D:/rag/.research_tmp/m5-live-drive-samples/output/pdf/*/EvidenceRAG-M5-attachment.pdf'
git diff --check 0440c31 HEAD
git log -1 --format=%H -- docs/knowledge-ingestion-plan.md
```

本轮改动为交接文档。沿用 `0440c31` 的全量 1,864 项后端测试、Ruff、mypy、前端 37 项单测、
格式和构建门禁，以及上文 M5 离线联合验收和独立 Milvus Standalone 整包恢复实测。
本轮增量验证为本机就绪、定时核对、角色和历史原件复查、PDF 提取与渲染检查及 Git 差异检查。

#### 飞书云盘附件与原生表格真实联调（2026-11-25）

从 `103ace4` 继续。资料负责人授权后直接打开「EvidenceRAG 测试资料」。
继续使用原飞书应用、云盘来源和 `m5-pilot`。两份 PDF 是从本机准备的合成附件。
原生表格在工作台显示为 `未命名.sheet.json`。
飞书会保留同名上传，第二次上传后把首版改名为 `EvidenceRAG-M5-attachment-v1.pdf`，
保留原对象。新文件沿用原文件名。工作台把首版改名识别为该对象更新，把第二版识别为新增对象。

以下时间为 UTC。工作台时间取接入清单和批次接口的首次观测，未测页面渲染。
飞书附件没有取得供应商的单点修改时间，表格编辑时刻也是操作者观测范围。

| 检查 | 附件首发 | 附件更新 |
| --- | --- | --- |
| 源端变更观测 | 上传操作自 19:03:46.454 开始，19:06:27.418 前已显示上传成功 | 新附件上传于 19:11:00.980–19:12:54.898。随后首版改名，19:17:35.971 的快照已包含改名 |
| 采集快照 | `b8f1e643ebb3e803a00dcf0e0fa14b244eeb47d47d2a6164c69ddb38444d2e25` | `fed033a02823b69637757ab1b3a12a42baccef0702c8c0ce83e13e078df79fdd` |
| 待审 UTC | 手动核对，19:07:18.893 入库，19:07:19.397 首次读到处理中，19:07:33.609 读到全批就绪 | 19:17:35.971 定时入库，19:18:40.837 首次读到全批就绪 |
| 解析和原件 | 2 份就绪，0 错误、0 跳过、0 移除。PDF 预览金额 `619.50 CNY`、日期 `2026-12-01` | 3 份就绪，0 错误、0 跳过、0 移除。新版 PDF 预览金额 `742.80 CNY`、日期 `2026-12-08` |
| 管理员发布 | 19:07:38.079，`import-55a044143a3c5749453a01387ae401a3`，代次 6 | 19:19:41.636，`import-c16c09dac9f95166f5b106efe86d21d1`，代次 7 |
| 员工引用和下载 | 19:12:26.226，引用、原文页和原件 `200`，定位第 1 页，1,773 字节原件的 SHA-256 与本机 v1 相等 | 19:22:18.397，同组 `200`，定位第 1 页，1,773 字节原件的 SHA-256 与本机 v2 相等 |

19:55:31.439–19:55:31.966 再次读取两版附件的保存调查、引用、原文页和下载，全部为 `200`，
页码和字节校验仍通过。两条有效引用所在的保存调查在最终回答生成阶段出现 `generation_timeout`，
引用及原件已从实际接口打开。

| 检查 | 原生表格首发 | 同一表格更新 |
| --- | --- | --- |
| 源端变更观测 | 19:32:46.807–19:32:49.504 创建表格。首批完整校验值编辑于 19:40:16.445–19:45:22.734 | 19:48:06.381–19:51:45.054 修改金额和日期 |
| 表格修订与采集快照 | 修订 3，`7b2e63aa78b84a1783d406b31814a60029db7eb09c34089b780493879ce8c251` | 修订 5，`a260e9ce656d792e845a317da02b68c8e1e610f6bf0c6acd42322bad85a453dd` |
| 待审 UTC | 19:47:14.713 入库，19:47:16.553 首次读到完整校验值所在批次就绪 | 19:52:27.524 定时入库，19:53:17.227 首次读到批次就绪 |
| 解析和原件 | 4 份就绪，0 错误、0 跳过、0 移除。`Sheet1!A1:C1` 含 `619.5`、`12/1/2026`、CNY 验收标记。受管 JSON 快照 20,596 字节 | 4 份就绪，0 错误、0 跳过、0 移除。原位置金额 `742.8`，日期 `12/8/2026`，币种 CNY。受管 JSON 快照 20,596 字节 |
| 管理员发布 | 19:47:20.732，`import-dfafb3606f5d1b22eee7d31ed3bea34a`，代次 8 | 19:53:20.990，`import-b8c0f9daa1ef51705d2d9ae682e9c520`，代次 9 |

员工检索新版表格返回 `200`，同时命中金额、日期和验收标记。
新版表格员工调查最终回答超时。19:58:44.057 核对该调查已生成的引用、原文页及快照下载，
均为 `200`，定位到 `Sheet1` 第 1 行（飞书返回范围 `A1:T1`），下载 SHA-256 与修订 5 一致。
首版表格最初两次调查在生成引用前超时。19:58:44.301 短暂切回首版并创建锁定该版本的员工调查，
19:58:44.917 切回新版。20:00:12.954 首版调查完成并生成回答，20:00:13.373 验证其引用、原文页
及快照下载均为 `200`，同样定位第 1 行，下载 SHA-256 与修订 3 一致。
当前发布为表格更新版，代次 11。结束前本机 `/readyz` 为 `200`，云盘核对正常，来源未隔离。

**单文件撤权待补**。首版 PDF 的分享设置显示「Who can duplicate, print or download」当前
允许有查看权限的用户。自动审查拒绝改为「Users with manage permission」，因为会临时影响该文件所有
非管理者的下载，现有授权未明确覆盖这一选项及受影响对象。源端设置未改变，撤权发现和生效未测。
需确认可对这一份合成 PDF 临时使用该设置并恢复。到位后用现有云盘来源手动核对，记录供应商下载及
清单表现，复查两版旧引用和原件，再恢复并重验。若 app 仍能下载，需用飞书支持的方式单独撤销
应用对该文件的有效读权限，再测隔离。

Wiki 获准子树、GitHub App、Webhook、AI Studio 仍按上节负责人及复验步骤推进。
本轮沿用已有全量门禁和恢复证据。复查时从指定 worktree 用上节 `psql` 命令查询批次与隔离，
把审计过滤条件加上 `action='library.activate'` 可核对发布时间。用员工账号在保存调查中打开
引用和版本原件，附件用上节 `Get-FileHash` 比较参考摘要。提交后执行 `git diff --check 103ace4 HEAD`
和 `git log -1 --format=%H -- docs/knowledge-ingestion-plan.md`。

#### 本机试点恢复与云盘复验（2026-11-26）

从 `0528d12` 续接。Windows 本机工作台回环端口拒绝连接，试点 PostgreSQL 日志记录了正常停机。
沿用原试点数据，先启动 `127.0.0.1:50621` 上的 PostgreSQL，再按原参数启动工作台。
`02:56:23.026 UTC`，`/readyz` 和工作台均返回 `200`。试点继续发布
`import-b8c0f9daa1ef51705d2d9ae682e9c520`（代次 11）。

- `02:57:38.853–02:57:43.209 UTC`，管理员可读接入清单，员工访问该清单为 `403`。
  两版 PDF 和两版表格的员工历史调查、引用、原文页及原件均为 `200`，
  四份下载 SHA-256 与各自采集原件一致，匿名下载均为 `401`。
  表格快照分别为修订 3 和 5，均定位 `Sheet1!A1:T1`。
- 本机通过 `indexes/m5-local-pilot/Connect-Feishu.ps1` 隐藏输入重新注入原应用密钥，恢复飞书 worker。
  `03:05:40.034 UTC` 手动核对返回 `204`，worker 于 `03:05:54.814 UTC` 完成，
  `03:05:55.505 UTC` 首次读到结果。4 份资料就绪，0 解析错误、0 跳过、0 移除。采集与发布快照一致，
  来源未隔离。`03:05:56.339–03:05:57.221 UTC` 再查两版 PDF，员工四个接口均为 `200`，原件摘要仍一致。

**单文件下载限制待测**。资料负责人已同意仅对 `EvidenceRAG-M5-attachment-v1.pdf` 暂时收紧
复制、打印和下载权限，测完恢复原值。专用测试夹在内置浏览器打开超时，Chrome 访问被自动审查拒绝，
理由是当前 Chrome 会话包含无关私人标签页。源端权限尚未修改，撤权发现和生效时间仍待实测。
资料负责人可在飞书打开该 PDF 的权限设置并配合做一次短时变更。员工复验沿用上节已保存的两条 PDF 调查，
新版作对照。限制后手动核对，记录供应商下载是否拒绝或对象是否从清单消失。若静默缺失，按操作说明隔离；
恢复原设置后再核对权限及历史原件。若应用仍可下载，需要单独验证应用对该文件的实际读权限撤销。

接入清单仍只有 1 个云盘来源，0 个 Wiki 来源和 0 个 GitHub 来源。Wiki 待飞书管理员和资料负责人
提供获准子树及样本。GitHub App 待运维配置应用凭据、安装管理员和维护者提供只读安装及仓库范围。
Webhook 待运维部署可达 HTTPS 接收端和签名配置。AI Studio 待运维配置令牌及库预算、资料负责人
提供获准外发样本。本轮继续使用现有发布和历史调查，没有新增首发、更新或发布。

从知识接入 worktree 复验。飞书 worker 停机后，连接脚本提示在本机隐藏输入密钥。以管理员登录，
对已有云盘来源点「立即核对」并查看批次及来源状态。随后用员工打开保存调查的引用、原文页及版本原件。

```powershell
(Invoke-WebRequest -Uri 'http://127.0.0.1:8000/readyz' -NoProxy -TimeoutSec 10).StatusCode
& ./indexes/m5-local-pilot/Connect-Feishu.ps1 # 飞书 worker 停机时
git diff --check 0528d12 HEAD
git log -1 --format=%H -- docs/knowledge-ingestion-plan.md
```

本轮在独立的临时 PostgreSQL 复跑全量后端门禁，`1,864 passed`，7 条依赖弃用提示。
Ruff 检查和格式、mypy、37 项前端单测、前端格式和生产构建均通过。
临时数据库已停止。M5 离线联合验收和独立 Milvus Standalone 恢复沿用既有实测证据。

#### 飞书首版 PDF 单文件下载限制实测（2026-11-26）

资料负责人在飞书将 `EvidenceRAG-M5-attachment-v1.pdf` 的复制、打印和下载改为「仅管理者」，
文件夹访问及新版 PDF 的权限沿用原值。源端设置的准确生效时间未取得。工作台在
`03:36:30.289 UTC` 读取的最近一次成功快照仍有 4 份资料，包含两版 PDF。

- `03:36:30.436 UTC` 请求手动核对，HTTP `204`。`03:36:43.502 UTC` 审计记录
  `feishu.source.access_unverified`，距请求约 13.07 秒。来源自动隔离，错误为
  `feishu_access_unverified`，步骤 `download`，错误路径经本机数据库确认是首版 PDF。
  `03:36:43.814 UTC` 首次从工作台接口读到隔离。未取得供应商原始 HTTP 状态。
- `03:36:44.065 UTC` 首次员工拒绝写入审计。至 `03:36:45.502 UTC`，两版 PDF 的保存调查、
  引用、原文页和下载共 8 个请求均返回 `403`。隔离按试点库生效。
- 资料负责人将首版 PDF 恢复为「有查看权限的用户」。`03:44:20.071 UTC` 发起权限重核，
  `03:44:32.476 UTC` 成功完成，采集快照与已发布快照相同。`03:44:33.083 UTC` 管理员恢复访问，
  `03:44:33.461 UTC` 首次从工作台接口确认已解除隔离。发布版本仍为
  `import-b8c0f9daa1ef51705d2d9ae682e9c520`，恢复操作把发布代次从 11 增至 12。
- `03:44:34.250–03:44:35.168 UTC`，两版 PDF 的保存调查、引用、原文页和下载共 8 个请求
  均恢复为 `200`，两份下载的 SHA-256 与各自发布原件一致。
  `03:45:48.910 UTC` 读到本次核对批次 4 份资料全部就绪，0 解析错误。

复验时用同一份首版 PDF 和新版对照，在切换限制前后发起「立即核对」。解除源端限制后点
「重新核对权限」，确认采集快照与发布一致，再点「确认恢复访问」。员工用原保存调查打开历史引用、
原文页和下载，按上节方法比较原件摘要。核对与隔离时间用上文 `psql` 命令查询
`feishu.source.sync`、`feishu.source.access_unverified`、`feishu.source.restore` 和 `result='denied'`。

提交前重跑后端全量 1,864 项测试、Ruff 检查及格式、mypy、前端 37 项单测、格式和生产构建，均通过。
测试使用独立的临时 PostgreSQL，结束后已停止。

#### M5 真实来源前置复核（2026-11-26）

从 `eff207e` 续接 `codex/knowledge-ingestion`，起始 worktree 干净。沿用 `m5-pilot`、原飞书应用和云盘来源。
当前版本为 `import-b8c0f9daa1ef51705d2d9ae682e9c520`，发布代次 12。

- `03:53:27.283 UTC` 和 `03:55:52.687 UTC`，本机 `/readyz` 均返回 HTTP `200`。独立飞书 worker 仍在运行，
  沿用已注入配置，本轮无需重新输入密钥。云盘成功核对时间从 `03:49:46.357 UTC` 前进到
  `03:55:00.190 UTC`，配置周期 300 秒。后一次核对无错误，来源未隔离。
- 当前采集和发布快照均为 `a260e9ce656d792e845a317da02b68c8e1e610f6bf0c6acd42322bad85a453dd`。
  最近采集批次 4 份就绪，其他状态 0 份。数据库中有 1 个云盘来源、0 个 Wiki 来源和 0 个 GitHub 来源。
- 本轮新来源首发、更新、发布和撤权实测均为 0 次。已有云盘文档、PDF、原生表格的真实首发、更新，
  PDF 下载限制及恢复，沿用上文对应记录。M5 离线联合验收和独立 Milvus Standalone 整包恢复沿用已有证据。

按 Wiki、GitHub App、AI Studio 的顺序复核前置条件。当前 shell、用户与机器环境、worktree 和
旧版 `D:/rag/.env` 中未发现 GitHub App ID、部署私钥路径或 AI Studio Access Token 主机配置，
检查只记录配置状态。运行中的试点 worker 未配置 OCR 库与日预算。
本分支中的 GitHub 触发方式为手动与定时核对，试点未发现 HTTPS 回调部署或签名配置。

| 项目 | 仍需提供及负责人 | 到位后复验 |
| --- | --- | --- |
| 飞书 Wiki | 飞书租户管理员确认原应用已开通 Wiki 只读权限，并对指定节点及内容对象有实际读权限。资料负责人提供获准子树、租户文档域名及可编辑的合成样本，注明可撤权的测试范围。 | 在 `m5-pilot` 登记子树。完成首发后修改正文或移动获准节点并更新，核对节点、挂载、块、解析及员工两版原件。获准后测试节点和应用撤权，记录显式错误或静默缺失、隔离、拒绝及恢复。 |
| GitHub App | 运维注入 App ID 和只供 worker 读取的 PEM 路径。安装管理员提供只读安装 ID，仓库维护者指定获准的私有仓库、分支和目录并准备更新提交。 | 手动核对首发，推送一次变更后等定时核对更新，检查目录边界、安装令牌范围和刷新、固定 commit 链接及新旧原件。获准后复验仓库移除和安装撤销、隔离及重新授权。 |
| GitHub Webhook | 运维与接收端维护者提供 GitHub 可达的 HTTPS 回调、已部署接收端和签名密钥。安装管理员配置事件订阅。 | 独立验证合法签名、无效签名拒绝、重复 delivery 去重，以及乱序、漏投后按轮询分支头收敛。GitHub App 轮询可先验收。 |
| AI Studio | 运维注入 Access Token、配置获准库与正数日预算。资料负责人提供明确获准外发的中文截图、拍摄通知、表格图片及更新样本。 | 同一目录、同一路径上传两版图片并发布，核对 OCR 任务 ID、重启后续查、额度、布局、金额、单位、日期、否定词与行列。复核员工两版引用与原图，获准后撤销员工库访问并核对拒绝和恢复。 |

从指定 worktree 运行以下检查。飞书 worker 停机时，在本机运行
`./indexes/m5-local-pilot/Connect-Feishu.ps1` 并用隐藏输入恢复。新来源就绪后按
[试点资料负责人操作说明](../knowledge-ingestion-pilot-operations.md)发布，逐轮记录远端修订、源端变更和
首次看到已解析待审的 UTC、触发方式、解析结果、发布版本及员工引用和原件。获准撤权单独记录发现、拒绝及恢复 UTC。

```powershell
[DateTime]::UtcNow.ToString('o')
(Invoke-WebRequest -Uri 'http://127.0.0.1:8000/readyz' -NoProxy -TimeoutSec 10).StatusCode
Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq 'python.exe' -and $_.CommandLine -match 'directory_ingestion_worker\.py' -and
    $_.CommandLine -match 'm5-local-pilot'
} | Select-Object ProcessId, ParentProcessId
$pilot = Get-Content -LiteralPath 'indexes/m5-local-pilot/runtime.json' -Raw -Encoding utf8 | ConvertFrom-Json
$sql = @'
BEGIN READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SELECT active_release, release_generation FROM libraries WHERE id='m5-pilot';
SELECT s.kind, s.last_checked, s.next_check, s.interval_seconds, s.error, s.error_step, s.isolated,
       observed.remote_commit AS observed_snapshot, published.remote_commit AS published_snapshot,
       (SELECT count(*) FROM directory_files f
        WHERE (f.library_id,f.batch_id)=(s.library_id,s.last_batch) AND f.status='ready') AS ready,
       (SELECT count(*) FROM directory_files f
        WHERE (f.library_id,f.batch_id)=(s.library_id,s.last_batch) AND f.status<>'ready') AS other
FROM feishu_sources s JOIN libraries l ON l.id=s.library_id
LEFT JOIN directory_batches observed ON (observed.library_id, observed.id)=(s.library_id,s.last_batch)
LEFT JOIN feishu_release_sources r ON (r.library_id,r.version,r.source_id)=(s.library_id,l.active_release,s.source_id)
LEFT JOIN directory_batches published ON (published.library_id,published.id)=(r.library_id,r.batch_id)
WHERE s.library_id='m5-pilot';
SELECT count(*) AS github_source_count FROM github_sources WHERE library_id='m5-pilot';
ROLLBACK;
'@
& 'D:/PostgreSQL/server/bin/psql.exe' -X -v ON_ERROR_STOP=1 --no-password "--dbname=$($pilot.database_url)" -c $sql
git diff --check eff207e HEAD
git log -1 --format=%H -- docs/knowledge-ingestion-plan.md
```

提交门禁沿用上文的全量复验命令。独立临时 PostgreSQL 上的后端测试通过 1,864 项（254.94 秒，
7 条依赖弃用提示），测试库已停止。Ruff 检查和格式、mypy、前端 37 项单测、格式检查及生产构建均通过。
构建仍有 Zod 注释位置提示。本节只读复验命令和 Git 差异检查均通过。

#### M5 Wiki 与 AI Studio 样本准备（2026-11-26）

从 `9b7626e` 继续。本机准备了同一 Wiki 文档的两版合成草稿，以及截图、倾斜纸面通知、表格各两版 PNG。
样本在 Git 忽略的 `D:/rag/.research_tmp/m5-source-samples/`。`wiki/v1` 与 `wiki/v2` 的文档同名，
`ocr/v1` 与 `ocr/v2` 各有三个同名相对路径。`expected.json` 保存金额、币种、日期、数量、否定词、
验收标记和 8 个文件的 SHA-256。已解码并目检全部 6 张 PNG，独立重算 8 个文件的摘要，全部匹配。
倾斜纸面通知为合成样本，真实手机拍摄样本仍待验。

- 飞书开放平台的内置浏览器请求超时。Chrome 打开现有 `EvidenceRAG 试点` 应用的权限页被自动审查拦截，
  理由是该页可能包含私有应用配置，当前授权未明确覆盖权限界面及 Wiki 测试范围。
  飞书租户管理员确认允许查看此应用的 Wiki 权限，并只授权读取专用合成测试子树后，继续建树、检查应用和资源权限。
- 授权到位后，在 Wiki 建立专用根节点和一篇子文档。按 v1 建正文和原生表格，附件可复用既有合成 PDF。
  工作台登记根节点后先采集并发布，通过员工会话验证引用和原件。保留同一子文档身份更新为 v2，再采集发布。
  记录远端修订、变更及首次待审 UTC、解析、发布收据和员工访问结果。撤权与恢复按上节步骤，在明确授权范围内实测。
- AI Studio 合成样本齐备。运维仍需部署令牌、配置获准库与日预算，并确认合成图片可发给服务。
  就绪后用同一目录来源依次上传 `ocr/v1` 和 `ocr/v2`，按上节检验实际 OCR 任务、解析和员工原图。
  GitHub App 和 Webhook 仍按上节的凭据、安装范围及回调配置交接。
- 本轮样本留在本机。Wiki 和 AI Studio 的真实采集、发布、员工引用与撤权结果仍待测。

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
$manifest = Get-Content -LiteralPath (Join-Path $samples 'expected.json') -Raw -Encoding utf8 | ConvertFrom-Json -AsHashtable
foreach ($version in 'v1','v2') {
    foreach ($entry in $manifest[$version].sha256.GetEnumerator()) {
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $samples $entry.Key)).Hash
        if ($actual -ine $entry.Value) { throw "SHA-256 mismatch: $($entry.Key)" }
    }
}
git diff --check 9b7626e HEAD
```

本轮复跑提交门禁。后端 1,864 项通过（252.61 秒，7 条依赖弃用提示），隔离的临时 PostgreSQL 已停止。
Ruff 检查和格式、mypy、前端 37 项单测、格式检查和生产构建均通过，构建仍有 Zod 注释位置提示。

#### M5 飞书 Wiki 首发与更新实测（2026-11-26）

从 `a7cb30e` 继续。经用户授权，现有飞书应用 `EvidenceRAG 试点` 新增
`wiki:node:read` 和 `wiki:node:retrieve`，开放平台两项均显示 Added，应用状态显示当前变更已发布。
创建「EvidenceRAG M5 合成 Wiki 验收」空白空间，仅空间成员可访问。将根文档链接设为 Restricted，
通过协作者界面向现有应用授予根页面及其子页面的 Can view 权限。采集成功确认应用身份具备有效读取权限。

两轮均编辑同一个 `Homepage` 根文档的合成段落。通过工作台 API 连接 `m5-pilot`，来源 ID 为
`9dee3bb89d56527cb1e5e26756e9774c`。本轮实测覆盖根节点、子节点列表的空结果和原生正文，
待补非空子树、原生表格、附件、分页和经授权的撤权与恢复。以下时间均为 UTC，
源端变更时间取操作者完成粘贴的观测，随后在飞书确认 Saved to cloud。

| 检查 | 首发 | 同一文档更新 |
| --- | --- | --- |
| 源端变更观测 | 05:27:09.080 | 05:38:36.114，05:39:28.808 确认已保存 |
| 飞书正文修订 | 2 | 3 |
| 采集快照 | `e63cc03737aa8c31b2729587b91060df6b15ad527e168dde5d1020e3709926c2` | `90201ea5cb410fcbf0ca620e8c2cf5307036067989185d78d3f2758d21e79ab7` |
| 触发、入库及首次已解析待审 | 05:29:57.950 发起登记，05:30:06.911 入库，05:30:08.526 首次读到待审 | 05:40:02.238 手动核对，05:40:10.773 入库，05:40:10.919 首次读到待审 |
| 解析 | 批次 `a3312cb743454299ad4522d03f015913`，1 份就绪，新增，10 个块、10 个 chunk，0 错误、0 跳过、0 移除 | 批次 `2e893ead5e44406787617325a995e717`，1 份就绪，更新，10 个块、10 个 chunk，0 错误、0 跳过、0 移除 |
| 审计发布时间及代次 | 05:32:31.238，`import-95710288f51a7929626c9ddd9d6cadda`，代次 13 | 05:40:19.141，`import-3157f46c047245f13982958709d1dc4e`，代次 14 |
| 版本原件 SHA-256 | `d2c88e0b6601486cd1535ffcc0028d04eddfb46efc83ab46b9177e8ee41ad634` | `db9c511a5ad7bd2c7aef07fa4d7f039670910bf2cde37a3e5fff248236037c6e` |

登记或手动核对至首次待审分别为约 10.6 和 8.7 秒。两轮预览均校对金额、币种、日期和否定规则，
并确认另一版的验收标记未出现。两版原件均为 3,994 字节的飞书原生文档快照。

05:40:36.204 和 05:41:02.134 分别用员工会话读到首版和新版的调查、引用 1、原文页及原件，
两组均返回 `200`，下载摘要与各自版本的采集原件一致。匿名原件请求各返回 `401`。
05:42:25.565 的复验中，两条调查均已完成回答。
05:41:38.224 复查 `/readyz` 返回 `200`，库发布代次 14，云盘和 Wiki 核对均无错误、未隔离。

非空子树、表格和附件由资料负责人补进同一专用空间，再运行手动核对并逐个抽查挂载、原文和原件摘要。
撤权测试待明确授权范围后，由飞书租户管理员或获授权的资料负责人仅对该专用子树操作，
按上文 M4 步骤记录发现、拒绝及恢复。GitHub App、Webhook 和 AI Studio 的前置条件及责任人见上文。

从指定 worktree 执行以下只读复验。两个 JSON 记录保存在本机 Git 忽略目录，
试点账号配置由命令在本机加载。

```powershell
$origin = 'http://127.0.0.1:8000'
$sampleDir = 'D:/rag/.research_tmp/m5-source-samples'
$live = Get-Content -LiteralPath "$sampleDir/wiki-live.json" -Raw -Encoding utf8 | ConvertFrom-Json
$citations = Get-Content -LiteralPath "$sampleDir/wiki-citations.json" -Raw -Encoding utf8 | ConvertFrom-Json
$employee = (Get-Content -LiteralPath 'indexes/m5-local-pilot/local-accounts.json' -Raw -Encoding utf8 | ConvertFrom-Json).employee
$login = Invoke-WebRequest -Uri "$origin/api/session/login" -NoProxy -Method Post -SessionVariable m5WikiEmployee -Headers @{Origin=$origin} -ContentType 'application/json' -Body ($employee | ConvertTo-Json -Compress) -TimeoutSec 10
if ($login.StatusCode -ne 200) { throw 'Employee login failed' }
foreach ($round in 'v1','v2') {
    $entry = $live.$round
    $runUrl = "$origin/api/investigations/$($entry.run)"
    $citationUrl = "$runUrl/citations/$($citations.$round.citation_id)"
    $run = Invoke-RestMethod -Uri $runUrl -NoProxy -WebSession $m5WikiEmployee -TimeoutSec 10
    if ($run.library_release -ne $entry.version) { throw 'Investigation release mismatch' }
    $cite = Invoke-WebRequest -Uri $citationUrl -NoProxy -WebSession $m5WikiEmployee -TimeoutSec 10
    $page = Invoke-WebRequest -Uri "$citationUrl/document" -NoProxy -WebSession $m5WikiEmployee -TimeoutSec 10
    $raw = Invoke-WebRequest -Uri "$citationUrl/original" -NoProxy -WebSession $m5WikiEmployee -TimeoutSec 10
    $raw.RawContentStream.Position = 0
    $hash = (Get-FileHash -InputStream $raw.RawContentStream -Algorithm SHA256).Hash
    $anonymous = Invoke-WebRequest -Uri "$citationUrl/original" -NoProxy -SkipHttpErrorCheck -TimeoutSec 10
    if ($hash -ine $entry.sha256 -or $anonymous.StatusCode -ne 401) { throw 'Original verification failed' }
    [pscustomobject]@{ Round=$round; Investigation=$run.status; Reason=$run.reason; Citation=$cite.StatusCode; Document=$page.StatusCode; Download=$raw.StatusCode; Anonymous=$anonymous.StatusCode; SHA256Match=$true }
}
git diff --check a7cb30e HEAD
```

提交门禁复跑通过。独立临时 PostgreSQL 上的后端 1,864 项测试通过（250.08 秒，7 条依赖弃用提示），
临时库已停止。Ruff 检查和格式、mypy、前端 37 项单测、格式检查及生产构建均通过。
M5 离线联合验收、独立 Milvus Standalone 整包恢复及真实云盘验收沿用上一轮证据。

#### M5 飞书 Wiki 原生表格与正文块分页实测（2026-11-26）

从 `a0cf100` 继续。复用 `m5-pilot`、现有飞书应用和已授权 Wiki 根页。
07:27 UTC 先复核代次 13、14 的历史调查、引用、原文页及原件，员工均返回 `200`，原件 SHA-256 分别与采集版本一致。

| 检查 | 结果（UTC） |
| --- | --- |
| 正文块分页 | 07:38:30.911 粘贴合成标记，07:39:21.649 飞书显示已保存。定时采集修订 5，07:39:52.933 入库，07:40:53.222 首次读到已解析待审。批次 `27596b2d0c0e45b396b61e6700765b35` 有 115 个块、114 个 chunk，103 条分页标记齐全。 |
| 原生表格源端更新 | 用正文「Table」入口插入 2 行 × 3 列原生表格，两行第一列分别放合成验收值。07:48:07.900 观测第一行录入，07:52:45.125 观测第二行录入，07:53:06.541 确认云端已保存。 |
| 定时采集及待审 | 正文修订 10，快照 `300b686a54f74e1ff2e69d24152aada7f8b466b8a819d57ff6f05ed8804d0dab`。07:53:18.261 入库，07:54:47.689 首次读到已解析待审。批次 `89981893e97143d0ad0854902835264f` 有 1 份更新且就绪的根页、1 个挂载、129 个块、116 个 chunk，0 个文件错误、0 跳过、0 移除。 |
| 解析和分页边界 | 原件有一个原生 `table` 块及六个 `table_cell` 块，预览有两行，核对了金额、币种、日期、数量和否定词。正文接口请求 `page_size=100`，本次原件汇集 129 个块，预览保留第 1 到 103 条分页标记及原有正文标记。 |
| 发布 | 管理端发布返回 `200`。07:56:06.221 激活 `import-307fa64121f7960aea54097365b6dd44`，代次 15。采集原件 47,578 字节，SHA-256 为 `1f75cdcb614222b321ef36908ba0eaa9d477ca96678f2224eda75ccf9e313c9d`。 |

- 正文末条员工调查 `ae99faf8339641c09d2b4011e8ee9e00` 已完成。07:58:00.910 核对调查、引用 1、
  原文页和原件均 `200`，下载摘要与采集原件一致，匿名原件返回 `401`。
- 原生表格第二行在 08:04:39.992 的员工检索排第 1。员工调查 `3aca8d0b3a2549cb9422bedb62986b03`
  已完成，返回 12 箱，引用标题指向表格第 2 行。08:06:40.824 核对调查、引用 1、原文页和原件
  均 `200`，下载摘要一致，匿名原件返回 `401`。第一行的两次问答均返回 `invalid_answer`，
  调查没有给出可用引用。第一行内容通过待审解析校对，员工问答仍待复验。
- HTML 粘贴曾生成一个内嵌 `sheet` 块，其单元格未进入正文预览。本轮表格通过正文原生 `table` 块验收。
  试探附件入口时产生的编辑字符已撤回。再次保存使上游到修订 13，待审批次
  `5b46df61480242cf85218becc13e64fb` 有 130 个块。08:05:30.112 实测待审文本预览与代次 15
  的已发布预览相同，该批次未发布。最后 `/readyz` 返回 `200`，Wiki 和云盘定时核对均成功且未隔离。

待办及复验顺序

- **子页面、附件和 Wiki 节点列表分页。** 资料负责人在同一根页下建合成子文档，复用现成的合成 PDF，
  在飞书确认子页位置和文件块后做一次采集及更新。逐项核对子页路径、挂载，附件解析及员工原件 SHA-256。
  这轮浏览器的 Wiki 目录控件始终在可视区外，附件入口尝试也未产生文件块。节点列表的 `page_size=50`，
  由资料负责人准备至少 51 个同一父节点下的合成子页后核对尾页挂载。正文块分页已通过。
- **Wiki 撤权与恢复。** 应用在该根页的协作者列表显示 `Can view`。自动审查拒绝 `Remove`，理由是
  当前用户指令未明确授权撤销该应用对根页及子页的读取权限，故本轮没有发生源端撤权。经用户明确授权后，
  由获准的资料负责人临时移除此应用对专用合成 Wiki 根页及其子页的查看权限。记下飞书操作 UTC，
  手动核对后等 `feishu.source.access_unverified`，测代次 13–15 的员工历史引用与原件 `403`。
  应用源端授权限于合成 Wiki，触发的 `m5-pilot` 隔离会暂时阻止整个试点库的员工访问。
  恢复相同查看范围后手动核对 `access_rechecked`，解除隔离并回测 `200` 和各版本摘要。
- **GitHub App、Webhook 和 AI Studio。** 本机复查未登记 GitHub 来源，当前 shell、用户及机器环境和
  两处 `.env` 未见 GitHub App ID、私钥路径和 AI Studio 令牌。安装管理员、仓库维护者及运维按前文
  M2–M4 交接补只读安装与获准仓库、HTTPS 接收端及验签配置、AI Studio 库日预算及样本外发确认。

以下命令从指定 worktree 执行，复验代次 15 的正文末条和原生表格第二行。先前两版的复验命令沿用上节。
采集、检索、员工引用及撤权前基线记录在本机 Git 忽略目录 `D:/rag/.research_tmp/m5-source-samples`。

```powershell
$origin = 'http://127.0.0.1:8000'
$samples = 'D:/rag/.research_tmp/m5-source-samples'
$live = Get-Content -LiteralPath "$samples/wiki-table-live.json" -Raw -Encoding utf8 | ConvertFrom-Json
$evidence = Get-Content -LiteralPath "$samples/wiki-table-citations.json" -Raw -Encoding utf8 | ConvertFrom-Json
$employee = (Get-Content -LiteralPath 'indexes/m5-local-pilot/local-accounts.json' -Raw -Encoding utf8 | ConvertFrom-Json).employee
$headers = @{Origin=$origin}
$login = Invoke-WebRequest -Uri "$origin/api/session/login" -NoProxy -Method Post -SessionVariable m5WikiFollowup -Headers $headers -ContentType 'application/json' -Body ($employee | ConvertTo-Json -Compress) -TimeoutSec 10
if ($login.StatusCode -ne 200) { throw 'Employee login failed' }
foreach ($key in 'pagination','table_second_row') {
    $entry = $evidence.$key
    $runUrl = "$origin/api/investigations/$($entry.run)"
    $citationUrl = "$runUrl/citations/$($entry.citation_id)"
    $run = Invoke-RestMethod -Uri $runUrl -NoProxy -WebSession $m5WikiFollowup -TimeoutSec 10
    if ($run.status -ne 'completed' -or $run.library_release -ne $live.publish.version) { throw 'Investigation mismatch' }
    $cite = Invoke-WebRequest -Uri $citationUrl -NoProxy -WebSession $m5WikiFollowup -TimeoutSec 10
    $page = Invoke-WebRequest -Uri "$citationUrl/document" -NoProxy -WebSession $m5WikiFollowup -TimeoutSec 10
    $raw = Invoke-WebRequest -Uri "$citationUrl/original" -NoProxy -WebSession $m5WikiFollowup -TimeoutSec 10
    $raw.RawContentStream.Position = 0
    $hash = (Get-FileHash -InputStream $raw.RawContentStream -Algorithm SHA256).Hash
    $anonymous = Invoke-WebRequest -Uri "$citationUrl/original" -NoProxy -SkipHttpErrorCheck -TimeoutSec 10
    if ($hash -ine $live.sha256 -or $anonymous.StatusCode -ne 401) { throw 'Original verification failed' }
    [pscustomobject]@{Case=$key; Citation=$cite.StatusCode; Document=$page.StatusCode; Download=$raw.StatusCode; Anonymous=$anonymous.StatusCode; SHA256Match=$true}
}
git diff --check a0cf100 HEAD
```

提交门禁通过。独立临时 PostgreSQL 上的后端测试 1,864 项通过（369.52 秒，7 条依赖弃用提示），
临时库已停止。Ruff 检查及格式、mypy、前端 37 项单测、格式检查和生产构建均通过。
构建有既有的 Zod 注释位置提示。Git 差异检查和上述只读命令均通过。

#### M5 飞书 Wiki 撤权、自动隔离及恢复实测（2026-11-26）

从 `f3390f9` 继续。用户明确授权临时移除 `EvidenceRAG 试点` 对专用合成 Wiki 根页及子页的查看权限，
完成后恢复原授权。本轮只操作该应用在该根页的协作者条目。工作台 `m5-pilot` 的库级隔离和恢复
通过正常核对及恢复接口验证。

| 事件 | UTC 与观测 |
| --- | --- |
| 撤权前 | 08:11:04.019–08:11:08.047 实测代次 13、14 及代次 15 的正文分页和表格两条引用。四组员工调查、引用、原文页、原件均 `200`，四次下载 SHA-256 匹配。 |
| 源端撤权 | 08:15:28.857 发起移除，08:15:50.530 操作返回。飞书「Manage collaborators」确认应用已移除。 |
| 发现及自动隔离 | 08:16:45.041 手动核对审计，返回 `204`。08:16:57.466 写入 `feishu.source.access_unverified`，距手动核对 12.425 秒。08:16:57.692 轮询见 `error_step=list`、`feishu_access_unverified`，Wiki 来源和试点库均隔离。 |
| 员工首次拒绝 | 08:16:58.113 首个调查返回 `403`，08:16:58.313 首个引用返回 `403`，08:16:58.701 首次原件下载返回 `403`。截至 08:17:01.444，四组共 16 个端点均返回 `403`。 |
| 源端授权恢复 | 08:21:39.174 提交，08:22:00.814 操作返回。恢复同一应用的 `Can view` 并保留 `Allow access to sub-pages`，关闭通知。 |
| 重新核对与解除隔离 | 08:22:32.976 手动核对审计。08:22:43.917 来源最近核对成功，08:22:44.315 读到 `access_rechecked=true` 且仍隔离。随后执行恢复，返回 `204`，08:22:44.475 写入 `feishu.source.restore`，距写入隔离审计 5 分 47.009 秒。 |
| 员工访问恢复 | 08:22:44.770 首个调查恢复 `200`，08:22:45.437 首次原件下载恢复 `200`。截至 08:22:48.325，四组共 16 个端点均返回 `200`，四次下载 SHA-256 匹配原发布版本。 |

恢复使库代次由 15 增到 16，在用发布版本是 `import-307fa64121f7960aea54097365b6dd44`。
飞书 Wiki 和云盘均无错误、未隔离，`/readyz` 返回 `200`。已发布 Wiki 快照为
`300b686a54f74e1ff2e69d24152aada7f8b466b8a819d57ff6f05ed8804d0dab`。重新核对生成的待审
批次 `72adc984bb0540a287a52bbd34447955` 对应修订 13 快照，留待审核。

本机逐请求记录在 Git 忽略目录 `D:/rag/.research_tmp/m5-source-samples/wiki-revocation-live.json`。
从指定 worktree 执行下列只读命令核对三个阶段的记录及路由结果。实时员工访问继续用前两节的只读复验命令。

```powershell
$file = 'D:/rag/.research_tmp/m5-source-samples/wiki-revocation-live.json'
$evidence = Get-Content -LiteralPath $file -Raw -Encoding utf8 | ConvertFrom-Json -AsHashtable
foreach ($mode in 'baseline','deny','recover') {
    $entry = $evidence[$mode][-1]
    $status = if ($mode -eq 'deny') { 403 } else { 200 }
    if ($entry.employee.Count -ne 4) { throw "Missing employee cases: $mode" }
    foreach ($case in $entry.employee.GetEnumerator()) {
        if ($case.Value.Count -ne 4 -or @($case.Value.Values | Where-Object status -ne $status).Count) {
            throw "Unexpected employee route status: $mode $($case.Key)"
        }
        if ($status -eq 200 -and $case.Value.original.expected_match -ne $true) {
            throw "Original digest mismatch: $mode $($case.Key)"
        }
    }
    [pscustomobject]@{Phase=$mode; RouteStatus=$status; SourceIsolated=$entry.after.isolated; LibraryIsolated=$entry.after.library_isolated; Generation=$entry.generation}
}
if (-not $evidence.deny[-1].after.library_isolated -or $evidence.deny[-1].after.error -ne 'feishu_access_unverified') { throw 'Isolation missing' }
if (-not $evidence.recover[-1].check.access_rechecked -or $evidence.recover[-1].after.library_isolated -or $evidence.recover[-1].generation -ne 16) { throw 'Recovery mismatch' }
git diff --check f3390f9 HEAD
```

后端 1,864 项测试通过（310.49 秒，7 条依赖弃用提示），隔离测试 PostgreSQL 已停止。
Ruff 检查及格式、mypy、前端 37 项单测、格式检查、生产构建、Git 差异检查和以上只读复验均通过。
构建仍有 Zod 注释位置提示。

#### M5 飞书 Wiki 非空子树首发与试点恢复（2026-11-26）

从 `7ab8dfa` 继续。复用 `m5-pilot`、现有飞书应用与专用合成 Wiki 树。
在 `Homepage` 下新建一篇合成子文档，通过同一来源 `9dee3bb89d56527cb1e5e26756e9774c` 定时采集。

| 检查 | 首发结果（UTC） |
| --- | --- |
| 源端与待审 | 08:44:43.317 观测到已保存的首版正文，08:48:53.666 定时采集批次入库，08:58:19.830 首次读到含首版正文的已解析待审；本轮没有手动核对。 |
| 修订与快照 | 子页修订 7，快照 `abd8a5399df13f4c1761632a964f29eb4d6cd4d2859c13f3be62b73c61d9bbbd`，批次 `dd4ca1d39b2d4ac3979174cee79dde51`。 |
| 解析及挂载 | 根页和子页共 2 份就绪，0 错误、0 跳过、0 移除。子页为新增，路径为 `Homepage/M5 合成附件验收子页.docx.json`，只有 1 个挂载，链接指向子页。3 个正文块生成 2 个 chunk。核对了验收标记、数量、日期和否定词，根页预览与已验收版本一致。 |
| 工作台发布 | 09:00:02.048 审计 `library.activate`，发布 `import-85b477bdeead397689aaf109bbdb9c18`，代次 17。子页原件 1,146 字节，本地复算 SHA-256 为 `dc520c6324d21d4ab1e602f5f6a13e3e9120e545a37cc499c3d026bea4b68035`。 |
| 员工调查 | 上轮成功创建 `e3f2e44a1b77474194269623c7faab5f`。员工答案、引用、原文页与对应下载仍待核对。 |

本轮浏览器复查子页仍显示首版正文。上轮的 PDF 文件选择调用超时，首版快照中的 `file` 块为 0。
恢复试点后，用员工会话先读取既有调查，核对调查绑定首版发布、引用含子页验收标记且链接指向同一子页、
引用与原文页和原件返回 `200`、原件 SHA-256 匹配，匿名下载返回 `401`。若既有调查失败，先记录原因。
随后保留同一子文档更新正文并确认云端保存，运行手动核对，检查修订递增和子页状态为 `updated`，发布后复核两版员工原件。
资料负责人在专用子页用飞书正文附件入口放入获准的合成 PDF，确认有原生文件块后才开始附件两版验证。
节点列表分页仍需资料负责人准备同父节点的至少 51 个合成子页，并核查尾页挂载。正文块分页及 Wiki 撤权恢复沿用上文证据。

16 UTC 复验时 `/readyz` 返回 `503 dependency_unavailable`，试点 PostgreSQL 的回环连接被拒绝。
数据库日志记录 11:52:00 UTC 退出。Windows 无法创建共享内存（错误 1455）。用新日志重启时，PostgreSQL 报已有共享内存仍被占用。
核对后发现旧主进程 34828 已退出，旧后端子进程 12756 仍在。当前权限停止该进程时 Windows 返回 Access Denied。
由本机管理员核对该进程仍为父进程 34828 的 PostgreSQL 后端后停止它，避免 PID 被重用。随后在同一工作区原路径恢复现有数据库。
飞书 worker 仍有进程，重启数据库后需确认定时成功核对时间继续推进。

```powershell
$pg = 'D:/PostgreSQL/server/bin'
$db = (Get-Item -LiteralPath 'indexes/m5-local-pilot/postgres').FullName
& "$pg/pg_ctl.exe" -D $db status
if ($LASTEXITCODE -eq 3) {
    $log = "D:/rag/.research_tmp/m5-pg-$([DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')).log"
    & "$pg/pg_ctl.exe" -D $db -l $log -o '-h 127.0.0.1 -p 50621' -w start
    if ($LASTEXITCODE) { throw 'Pilot database start failed' }
} elseif ($LASTEXITCODE -ne 0) { throw 'Unexpected pilot database status' }
(Invoke-WebRequest -Uri 'http://127.0.0.1:8000/readyz' -NoProxy -TimeoutSec 10).StatusCode
$samples = 'D:/rag/.research_tmp/m5-source-samples'
$first = (Get-Content -LiteralPath "$samples/wiki-child-live.json" -Raw -Encoding utf8 | ConvertFrom-Json).v1
$digest = (Get-FileHash -Algorithm SHA256 -LiteralPath "$samples/wiki-child-v1-original.json").Hash
if ($digest -ine $first.sha256 -or $first.publish.generation -ne 17) { throw 'Child v1 evidence mismatch' }
[pscustomobject]@{ Batch=$first.batch.id; Revision=$first.revision; Run=$first.run; Release=$first.publish.version; SHA256Match=$true }
```

本机 shell、用户及机器环境、两个检出的 `.env` 仍未见 GitHub App ID、私钥路径或 AI Studio Access Token。
GitHub App 仍由运维、安装管理员和仓库维护者补只读凭据与范围。Webhook 仍待接收端维护者部署可达 HTTPS 端点并设置验签。
AI Studio 仍由运维配置令牌、获准库与日预算，再由资料负责人确认样本外发。到位后按前文相应步骤首发和更新。

全量后端在独立临时 PostgreSQL 上通过 1,864 项测试（241.24 秒，7 条依赖弃用提示），测试数据库已停止。
上轮失败的语义元数据漂移用例单独复跑通过。Ruff 检查及格式、mypy、前端 37 项单测、格式检查和生产构建均通过。

#### M5 试点数据库恢复与子页首版员工复验（2026-11-26）

从 `925c6e0` 继续。旧主进程已退出，残留后端仍占用旧共享内存及原回环端口 50621。
以管理员身份终止进程仍被 Windows 拒绝，PostgreSQL 自带的 TERM 命令也未使残留进程退出。
C 盘现有卷影副本的试读结果有多份文件含异常零字节，隔离副本启动失败。试点继续使用从原数据目录读取的独立副本。

复制前后两次确认原 PostgreSQL 主进程停止。数据库和 WAL 无目录链接、无外置表空间。
原目录复制前、复制后与独立副本的 1,096 份文件 SHA-256 全部一致，排除运行时的 `postmaster.pid` 和 `postmaster.opts`。
副本完成 WAL 自动恢复，实测保留 `import-85b477bdeead397689aaf109bbdb9c18`、库代次 17、
发布审计和首版调查。原数据目录保留。Windows 没有重启。

- 当前 PostgreSQL 数据目录为 `D:/rag/.research_tmp/m5-pg-physical-b45f03f6/postgres`，监听 `127.0.0.1:55438`。
  工作台已连接恢复库。本机忽略的 `indexes/m5-local-pilot/runtime.json` 同步更新了连接端口。
  工作台仍使用原 Milvus 路径和原件目录，`/readyz` 返回 `200`。
- 16:36:50.613 UTC，员工调查 `e3f2e44a1b77474194269623c7faab5f` 已完成回答，绑定代次 17 的发布版本。
  引用 1 命中首版子页且来源链接与其挂载一致。调查、引用、原文页和原件分别返回 `200`。
  原件为 1,146 字节，SHA-256 与发布原件一致。匿名原件返回 `401`。
- 飞书 worker 尚需切到 `55438`。由持有密钥的人在 PowerShell 7 运行
  `indexes/m5-local-pilot/Connect-Feishu.ps1`，在本机隐藏提示输入原 App Secret。
  检查云盘和 Wiki 最近成功核对时间超过各自原值 `11:51:17.095569 UTC`、`11:47:48.038986 UTC`，
  再继续子页更新和原生 PDF 附件的首发与更新实测。

可从指定 worktree 复核当前端口，以及已保存的员工复验记录。文件在本机 Git 忽略目录。

```powershell
$cfg = Get-Content -LiteralPath 'indexes/m5-local-pilot/runtime.json' -Raw -Encoding utf8 | ConvertFrom-Json
if ($cfg.postgres_port -ne 55438) { throw 'Pilot PostgreSQL port changed' }
(Invoke-WebRequest -Uri "$($cfg.origin)/readyz" -NoProxy -TimeoutSec 8).StatusCode
$test = Get-Content -LiteralPath 'D:/rag/.research_tmp/m5-source-samples/wiki-child-v1-employee.json' -Raw -Encoding utf8 | ConvertFrom-Json
if ($test.generation -ne 17 -or $test.run_status -ne 'completed' -or -not $test.matched_original -or
    ($test.route_statuses -join ',') -ne '200,200,200,200' -or $test.anonymous_original_status -ne 401) {
    throw 'Wiki child v1 evidence mismatch'
}
$test | Select-Object observed_utc, run, generation, citation_id, employee_original_sha256
```

#### M5 Wiki 子页更新与原生 PDF 附件实测（2026-11-27）

从 `b89be82` 继续。启动原恢复副本 `D:/rag/.research_tmp/m5-pg-physical-b45f03f6/postgres`，
监听 `127.0.0.1:55438`。工作台继续用同一 Milvus 和原件目录，启动时用 `--env D:/rag/.env`
加载现有供应商配置。03:21:51.259 UTC 复验 `/readyz` 为 `200`，代次 17 的员工首版调查、
引用、原文页和原件均为 `200`，匿名下载为 `401`。

用户在 PowerShell 7 通过 `indexes/m5-local-pilot/Connect-Feishu.ps1` 的本机隐藏提示输入原应用密钥。
Windows PowerShell 5.1 缺少脚本调用的 `Invoke-WebRequest -NoProxy` 参数。
03:25:13.776 UTC Wiki 核对成功，03:25:21.052 UTC 云盘核对成功。两者均超过恢复前最后成功时间，
无错误、未隔离。已保存的两版子页调查和附件证据可用以下记录复验。

| 检查（UTC） | 子页正文更新 | 子页插入首版 PDF | 同一子页补入第二版 PDF |
| --- | --- | --- | --- |
| 源端观测 | 编辑调用超时，准确保存时刻未取得。03:25:13.776 核对仍为首版，03:30:21.097 已采集新版，后续浏览器显示已保存。 | 03:43:36.078 确认已选择文件，随后页面显示文件卡片和 Saved to cloud。 | 03:53:37.542 确认已选择文件，随后页面显示两张已保存的文件卡片。保留首版，以带 `-v2` 后缀的文件名区分第二版。 |
| 采集与待审 | 手动核对返回 `204`。03:30:21.085 入库，03:30:49.500 完整复验已解析待审。修订 8，批次 `da824172b8a04db78520c612e6944e93`。 | 定时核对，03:45:43.454 入库，03:46:31.791 首次读到已解析待审。修订 12，批次 `2df9d0b887c24decb672b856f6b8b509`。 | 03:54:49.946 手动核对返回 `204`，03:54:58.893 入库，03:55:02.512 首次读到已解析待审。修订 16，批次 `39a58ca2e63145b1b54d6f92a7ab246c`。 |
| 解析 | 两份文档就绪。根页预览一致，子页 `updated`，同一对象、同一路径、一个挂载。3 个正文块，2 个 chunk，数量、日期和否定词均匹配。 | 三份资料就绪。一个原生 `file` 块，PDF 为新增，一个挂载，链接定位文件块，5 个 chunk。金额、币种和有效日期预览均匹配。 | 四份资料就绪。两个原生 `file` 块，第二版为新增，一个挂载，链接定位新文件块，5 个 chunk。两版以独立附件保留。 |
| 发布 | 03:30:55.309，`import-858658dc1d86a479f2c2cf16ac9a34d8`，代次 18。 | 03:46:38.131，`import-e64fe3499bf825a23590d9b5d9d6931e`，代次 19。 | 03:55:08.755，`import-148beec22c207920c1ea16163c5db4a3`，代次 20。 |

三个正式批次均无文件解析错误、跳过项或移除候选。采集快照依序为
`9ca433c607aad812f03e9a9e3b25dfa9aff258ae3b9db79b4e909cc45e85a78a`、
`e3feb84243e453eaae5a806d6b09d973c1018b03a056d097ad314a22c5e6108f`、
`38a9870dc420089bd692781c91656dfb0bc1a012a5004283ec57b3a6ea6716b7`。
两版 PDF 均为 1,773 字节，管理端采集原件与本机各版 PDF 逐字节一致，SHA-256 依序为
`7a19d65951b8af7e4b5ff6762200c728803bd5d7d1b608b775b711358a7dc1cc` 和
`571d41340bc5e2998ce06dce3d1882f4425056ccf7507406292478f161bab3ad`。
在专用子页中，浏览器恢复后点击正文空白段落，输入 `/`，选择 `Video or File`。
点击控件前订阅文件选择事件，再向选择器传入本机 PDF 绝对路径。仅在页面显示正确文件名且已保存后进入采集核对。

子页正文两版员工调查 `e3f2e44a1b77474194269623c7faab5f` 和 `a6aedcbcc3734c7d8d2b671d1f7cc23c`
均完成回答，绑定各自发布版本。03:31:41.046 与 03:32:17.838 UTC 复验引用 1、原文页和原件均为 `200`，
摘要与各自采集版本一致，匿名下载均为 `401`。

两版 Wiki PDF 均进入员工前十条检索结果。首版 PDF 的金额、日期、编号片段分别排第 2、3、6，
第二版 PDF 的金额、日期片段排第 3、5。此前云盘留有相同内容的 PDF，第二版还有表格带相同金额和日期。
首版两条调查分别出现 `generation_timeout` 和 `insufficient_evidence`，未产生 Wiki PDF 引用。
第二版初次调查完成，引用了云盘表格。03:57:43.878–03:57:44.182 UTC 在代次 20 分别按文件名、唯一文件块锚点
和 PDF 编号发起两条调查。首版 `b102cc7d36724a28bbbc6bfb353aa3d3` 到 03:58:45.050 返回
`generation_timeout`，新版 `8f49b0dce9ae474c98be9dc9c32952f4` 到 03:59:09.995 返回
`insufficient_evidence`。两条均未产生可核对的 Wiki PDF 引用，员工经引用访问原文页及下载摘要仍待验收。
复验时由资料负责人准备只出现在 Wiki 中的合成 PDF 内容，发布后以专属编号查询，检查引用链接锚点、
原文页、原件下载、SHA-256 和匿名拒绝。当前员工检索和调查记录分别保存在 `wiki-attachment-search.json`
与 `wiki-attachment-targeted.json`。

节点列表分页仍待实测。资料负责人在获准测试树下准备同父节点至少 51 个可列举节点，
用少量实际文档配合指向同一获准文档的快捷方式等测试节点，使不同可导入对象及原生附件合计在 50 份以内。
采集并核对尾页挂载，最后查员工引用和下载。Wiki 正文块分页、Wiki 撤权恢复及飞书云盘验收沿用此前证据。

GitHub 来源计数仍为 0，本机环境及两个检出的 `.env` 未发现 GitHub App ID、私钥路径和 AI Studio 令牌。
GitHub App 由运维和安装管理员补凭据、仓库维护者确认只读试点路径，再按 M3 交接实测首发和更新。
Webhook 由接收端维护者提供可达 HTTPS 地址和验签配置，再测签名、去重及漏投补核对。
AI Studio 由运维配置令牌、获准库和正数日预算，资料负责人确认合成 OCR 样本外发，再按 M2 交接实测两版及重启续查。

从指定 worktree 查看本机 Git 忽略目录中的记录，员工正文和 PDF 的验收分别对照对应采集版本。

```powershell
$dir = 'D:/rag/.research_tmp/m5-source-samples'
$pilot = Get-Content -LiteralPath 'indexes/m5-local-pilot/runtime.json' -Raw -Encoding utf8 | ConvertFrom-Json
$child = Get-Content -LiteralPath "$dir/wiki-child-live.json" -Raw -Encoding utf8 | ConvertFrom-Json
$employee = Get-Content -LiteralPath "$dir/wiki-child-history-recheck.json" -Raw -Encoding utf8 | ConvertFrom-Json
$pdf = Get-Content -LiteralPath "$dir/wiki-attachment-live.json" -Raw -Encoding utf8 | ConvertFrom-Json
(Invoke-WebRequest -Uri "$($pilot.origin)/readyz" -NoProxy -TimeoutSec 8).StatusCode
foreach ($phase in 'v1','v2') {
    $case = $employee.$phase
    if ($case.release -ne $child.$phase.publish.version -or ($case.route_statuses -join ',') -ne '200,200,200,200' -or
        $case.employee_original_sha256 -ne $child.$phase.sha256 -or $case.anonymous_original_status -ne 401) {
        throw "Wiki child evidence mismatch: $phase"
    }
    $sample = "D:/rag/.research_tmp/m5-live-drive-samples/output/pdf/$phase/EvidenceRAG-M5-attachment.pdf"
    if ((Get-FileHash -LiteralPath $sample -Algorithm SHA256).Hash -ine $pdf.$phase.sha256) {
        throw "Wiki PDF evidence mismatch: $phase"
    }
    $pdf.$phase | Select-Object revision, batch, generation, version, sha256
}
```

全量后端在独立临时 PostgreSQL 上通过 1,864 项测试（245.35 秒，7 条既有依赖弃用提示），临时库已停止。
Ruff 检查及格式、mypy、前端 37 项单测、前端格式检查和生产构建均通过，构建仍报告 Zod 注释位置提示。

#### M5 Wiki 专用 PDF 员工引用复验（2026-11-27）

从 `78b4764` 继续。在既有获准子页增加一份只用于 Wiki 的合成 PDF，保留两份已发布附件。
04:11 UTC 复核工作台和云盘可用，Wiki 无错误且未隔离，当前库代次 20。

首份试样在 04:19:39.989 UTC 确认云端保存。04:20:39.733 UTC 批次
`2776b8994a974ea4b5bf3a1c0dc40603` 入库。原件与本机 1,803 字节的 PDF 一致。PDFium 单独提取
可读，而使用 worker 相同配置的 Docling 在本机和试点均未产出正文块，工作台将其标为
`empty_document`。04:23:17.668 UTC 验证默认准备接口返回 `409 directory_batch_failed`。
此前发布代次仍为 20。本文只记录这一份试样的结果。

用独立编号生成替代 PDF，上传前先走与 worker 相同的本机 `parse_local(".pdf", raw)`，得到 5 个块、0 个警告，
确认编号和数量在第 1 页同一文本块。04:23:30.316 UTC 员工上传前检索返回 `200`，前十条没有新编号。
替代件于 04:27:04.137 UTC 确认云端已保存。04:31:49.112 UTC 确认撤下本轮失败测试卡片，
两份已发布附件和替代件仍在子页。失败批次及本机原件保留作复验。

04:33:30.233 UTC 手动核对，返回 `204`。04:33:37.869 UTC 批次 `5b36f004cb364ef290a6d32367012b2e`
入库，04:33:39.231 UTC 首次读到 5 份资料均已解析待审（0 错误、0 跳过、0 移除）。
Wiki 子页修订 25，含三个原生 `file` 块。替代 PDF 作为新增，链接定位至对应文件块，生成 5 个 chunk。
根页预览与此前一致，两份旧 PDF 状态均为 `unchanged` 且对应原件摘要一致。
替代 PDF 为 1,962 字节，采集原件与本机文件逐字节一致，SHA-256 为
`ba1a3aace93277369b7236553bb311d4452b3107415a421dbca5c80c98ff1f5c`。
采集快照为 `158002079e10febf075fb2fff64901079a01860320a272b9a4d2ed311da9a2c4`。
04:33:49.315 UTC 按默认严格模式发布 `import-60c8463a80fa619e7e53887e7c5bd648`，代次 21。

04:33:49.824 UTC 发起员工调查 `50aaba4b2c4c4e09adc411a889bbeb15`，问题只包含新编号和待查数量。
员工检索返回 `200`，第 1 条命中新 Wiki PDF，前十条中的同编号正文只来自该文件块。
调查在最终生成阶段返回 `generation_timeout`，已生成的引用 1 指向正确的 Wiki 文件块。
04:35:41.633 UTC 起核对调查、引用、原文页、下载和在线预览，均返回 `200`。原文页定位第 1 页，
在线预览为 `application/pdf`，预览与下载均匹配本机原件和采集摘要，匿名下载为 `401`。
04:37:40.738 UTC 再次只读复验，结果一致。中文数量问题的重试
`c33761516a244ec7a325637f0c79e629` 返回 `invalid_answer`，同编号检索仍排第 1。

04:39:09.325 UTC 发起原句引用调查 `431f80fcb187434ab8559a1933d32bd0`。
04:40:42.070 UTC 复验为 `completed / answered`，回答给出正确数量并在同一个回答块使用引用 1，
该引用只指向新 PDF 的 Wiki 文件块。调查、引用、原文页、下载与在线预览均为 `200`，
原文页仍定位第 1 页，预览与下载逐字节匹配本机原件，匿名下载为 `401`。
以下只读命令复验这次完成的调查。

```powershell
$origin = 'http://127.0.0.1:8000'
$dir = 'D:/rag/.research_tmp/m5-source-samples/wiki-only'
$published = Get-Content -LiteralPath "$dir/publication.json" -Raw -Encoding utf8 | ConvertFrom-Json
$evidence = Get-Content -LiteralPath "$dir/employee-accepted.json" -Raw -Encoding utf8 | ConvertFrom-Json
$user = (Get-Content -LiteralPath 'indexes/m5-local-pilot/local-accounts.json' -Raw -Encoding utf8 | ConvertFrom-Json).employee
$null = Invoke-WebRequest -Uri "$origin/api/session/login" -NoProxy -Method Post -SessionVariable empWikiPdf -Headers @{Origin=$origin} -ContentType 'application/json' -Body ($user | ConvertTo-Json -Compress) -TimeoutSec 8
$run = "$origin/api/investigations/$($evidence.run)"
$target = "$run/citations/$($evidence.citation_id)"
$investigation = Invoke-RestMethod -Uri $run -NoProxy -WebSession $empWikiPdf -TimeoutSec 8
$cite = Invoke-RestMethod -Uri $target -NoProxy -WebSession $empWikiPdf -TimeoutSec 8
$page = Invoke-WebRequest -Uri "$target/document" -NoProxy -WebSession $empWikiPdf -TimeoutSec 8
$pdf = Invoke-WebRequest -Uri "$target/original" -NoProxy -WebSession $empWikiPdf -TimeoutSec 8
$inline = Invoke-WebRequest -Uri "$target/original?inline=1" -NoProxy -WebSession $empWikiPdf -TimeoutSec 8
$anon = Invoke-WebRequest -Uri "$target/original" -NoProxy -SkipHttpErrorCheck -TimeoutSec 8
$pdf.RawContentStream.Position = 0
$inline.RawContentStream.Position = 0
$digest = (Get-FileHash -InputStream $pdf.RawContentStream -Algorithm SHA256).Hash
$viewDigest = (Get-FileHash -InputStream $inline.RawContentStream -Algorithm SHA256).Hash
if ($investigation.status -ne 'completed' -or $investigation.reason -ne 'answered' -or
    $investigation.library_release -ne $published.version -or $cite.source_url -ne $published.pdf_source -or
    $page.Content -notmatch '#page=1' -or $anon.StatusCode -ne 401 -or
    $digest -ine $published.pdf_sha256 -or $viewDigest -ine $published.pdf_sha256) {
    throw 'Employee Wiki PDF citation mismatch'
}
[pscustomobject]@{ Citation = $evidence.citation_id; Page = $page.StatusCode; Download = $pdf.StatusCode; Inline = $inline.StatusCode; Anonymous = $anon.StatusCode; SHA256 = $digest }
```

本机 `/readyz` 返回 `200`，云盘和 Wiki 均无错误、未隔离。此前两份同内容云盘 PDF 与 Wiki 附件的
回答消歧用例沿用上一轮结果。Wiki 节点列表分页仍需要同父节点超过 50 个节点的测试输入。
复查 GitHub 来源计数为 0，仍缺 GitHub App ID 和私钥路径。Webhook 的 HTTPS 接收端和验签配置、
AI Studio 令牌及预算继续按上一节的责任人和步骤准备。

独立临时 PostgreSQL 的后端 1,864 项通过（213.80 秒，7 条既有弃用提示），临时库已停止。
Ruff 检查及格式、mypy、前端 37 项单测、前端格式和生产构建均通过。

#### M5 飞书 Wiki 节点列表真实分页（2026-11-27）

从 `7725f87` 继续。在既有获准的「M5 合成附件验收子页」下，通过目录菜单 `Upload or Import → Upload Local File`
一次上传 52 个同父节点文件。样本由 51 个合成 ZIP 和一个可导入的 TXT 组成。ZIP 在节点清点中可见，
但其扩展名会进入解析前的跳过清单，因而可以实测超过 50 个节点，同时保持可导入资料总量低于每批 50 份上限。
04:55:20.957 UTC 发起选择，04:56:25.357 UTC 观测到已选中，04:58:22.011 UTC 飞书显示全部 52 份已上传。
文件和摘要清单保存在本机忽略目录 `D:/rag/.research_tmp/m5-source-samples/wiki-pagination/`。

上传期间本机 PostgreSQL 子进程异常，日志记录 04:57:53.212 UTC 试点数据库停机。
在原试点恢复目录和端口 55438 启动 PostgreSQL，05:00:15.187 UTC `/readyz` 恢复 `200`。
保留现有工作台和飞书 worker 进程，worker 重新连库后于 05:00:26.633 UTC 写入批次
`c02ebe36fc83487aaf79a608b3534d1f`。

05:00:54.421 UTC 对原 Wiki 来源手动核对，返回 `204`。在同一 worker 尝试 102 中只读采样数据库检查点，
以文件名差集确定确实落在第二页的两个节点。以下页数为 worker 累计值，其中包含先前列出的上级目录。

| 阶段（UTC） | 累计第 2 页 | 累计第 3 页 |
| --- | --- | --- |
| 首次清点 | 05:00:57.133，已见 50 个样本节点，存在下一页游标 | 05:00:57.742，已见 52 个样本节点，游标耗尽 |
| 下载后复核 | 05:01:05.983，已见 50 个样本节点，存在下一页游标 | 05:01:06.474，已见 52 个样本节点，游标耗尽 |

两轮第二页均补齐 `M5-Wiki-Pagination-51.zip` 和 `M5-Wiki-Pagination-99-GLASSHERON.txt`。
05:01:06.508 UTC 核对完成，批次与自动采集一致。51 个 ZIP 全部以 `feishu_unsupported:file` 跳过，
清单没有额外跳过项。六份可导入资料全部就绪，零解析错误、零移除，五份此前资料均为 `unchanged`。
第二页 TXT 为新增，一个挂载、一个 chunk，引用源地址指向对应 Wiki 节点。管理端原件与本机 67 字节的样本一致，
SHA-256 为 `ee82e8ba3cba0d6db65fe7da6a20ce213e11ebcd81aa40bfdcb706820e53f9fc`。
05:02:37.922 UTC 完成发布前核验，代次 21 员工搜索 `200` 且前十条不含新编号。
05:02:51.980 UTC 按严格模式发布 `import-88ddad197d7e81ebc5585586d1a2225b`，代次 22，
采集快照为 `6693abd3e8347e263ca00673b410b54f82069717a54e81cd7234e1e9149b175b`。

05:02:52.406 UTC 发起员工调查 `2c2b6ad3c5df44289893b59dbe1294e0`。
05:04:11.676 UTC 复验为 `completed / answered`，回答给出正确数量并引用第二页 TXT 的 Wiki 节点。
发布后员工检索排第 1。调查、引用 1、原文页和原件下载均为 `200`，原文页含该引用片段。
下载与本机 TXT 逐字节一致，匿名下载为 `401`。同次复验中，代次 21 的 Wiki 专用 PDF 历史下载仍为 `200`，
其 SHA-256 与原发布证据一致。

从指定 worktree 使用 PowerShell 7 复验分页快照和已保存的员工引用。检查点、发布和员工证据均位于上述本机忽略目录。

```powershell
$dir = 'D:/rag/.research_tmp/m5-source-samples/wiki-pagination'
$check = Get-Content -LiteralPath "$dir/checkpoints.json" -Raw -Encoding utf8 | ConvertFrom-Json
$published = Get-Content -LiteralPath "$dir/publication.json" -Raw -Encoding utf8 | ConvertFrom-Json
$evidence = Get-Content -LiteralPath "$dir/employee-accepted.json" -Raw -Encoding utf8 | ConvertFrom-Json
foreach ($phase in 'scan','verify') {
    $first = $check.observations | Where-Object { $_.phase -eq $phase -and $_.expected_nodes_seen -eq 50 } | Select-Object -First 1
    $last = $check.observations | Where-Object { $_.phase -eq $phase -and $_.expected_nodes_seen -eq 52 } | Select-Object -First 1
    $tail = @($last.names | Where-Object { $_ -notin $first.names })
    if (-not $first.outstanding_cursor -or $last.outstanding_cursor -or $last.scan_pages -ne ($first.scan_pages + 1) -or
        $first.attempt -ne $last.attempt -or ($tail -join ',') -ne 'M5-Wiki-Pagination-51.zip,M5-Wiki-Pagination-99-GLASSHERON.txt') {
        throw "Wiki pagination evidence mismatch: $phase"
    }
}
$origin = 'http://127.0.0.1:8000'
$user = (Get-Content -LiteralPath 'indexes/m5-local-pilot/local-accounts.json' -Raw -Encoding utf8 | ConvertFrom-Json).employee
$null = Invoke-WebRequest -Uri "$origin/api/session/login" -NoProxy -Method Post -SessionVariable empPaged -Headers @{Origin=$origin} -ContentType 'application/json' -Body ($user | ConvertTo-Json -Compress) -TimeoutSec 8
$run = "$origin/api/investigations/$($evidence.run)"
$link = "$run/citations/$($evidence.citation)"
$investigation = Invoke-RestMethod -Uri $run -NoProxy -WebSession $empPaged -TimeoutSec 8
$cite = Invoke-RestMethod -Uri $link -NoProxy -WebSession $empPaged -TimeoutSec 8
$page = Invoke-WebRequest -Uri "$link/document" -NoProxy -WebSession $empPaged -TimeoutSec 8
$raw = Invoke-WebRequest -Uri "$link/original" -NoProxy -WebSession $empPaged -TimeoutSec 8
$anon = Invoke-WebRequest -Uri "$link/original" -NoProxy -SkipHttpErrorCheck -TimeoutSec 8
$raw.RawContentStream.Position = 0
$digest = (Get-FileHash -InputStream $raw.RawContentStream -Algorithm SHA256).Hash
if ($investigation.status -ne 'completed' -or $investigation.reason -ne 'answered' -or
    $investigation.library_release -ne $published.version -or $cite.source_url -ne $published.source_url -or
    $digest -ine $published.sha256 -or $anon.StatusCode -ne 401 -or $page.Content -notmatch 'GLASSHERON-WK-2951') {
    throw 'Wiki tail-node citation mismatch'
}
[pscustomobject]@{ Page = $page.StatusCode; Download = $raw.StatusCode; Anonymous = $anon.StatusCode; SHA256 = $digest }
```

GitHub 来源计数仍为 0，本机尚无 GitHub App ID、私钥路径和 AI Studio 令牌。
GitHub App、Webhook 和 AI Studio 的账号、安装范围、HTTPS 接收端、验签与预算继续按前文交接准备。
两份与云盘重复的 PDF 引用消歧沿用上轮欠项。

独立临时 PostgreSQL 的后端 1,864 项通过（209.94 秒，7 条既有弃用提示），临时库已停止。
Ruff 检查及格式、mypy、前端 37 项单测、前端格式及生产构建通过。

#### M5 Wiki 与云盘重复 PDF 的员工引用复验（2026-11-27）

从 `b137b05` 继续。在已有代次 22（`import-88ddad197d7e81ebc5585586d1a2225b`）复验，两版 Wiki
附件和两份云盘副本同时可检索。探针用现有员工会话，启动时 `/readyz` 为 `200`。

| 证据 | 首版 `PILOT-ATTACH-61` | 第二版 `PILOT-ATTACH-74` |
| --- | --- | --- |
| 员工按编号检索 | `200`，云盘 PDF 第 1，Wiki 文件块第 2 | `200`，云盘 PDF 第 1，Wiki 文件块第 2 |
| 明确要求引用 Wiki 附件的调查 | 05:10:37.241 UTC 提交 `39c9cbf7d9274c81b19948c320282832`，05:13:41.761 UTC 复验 `failed / generation_timeout`，无引用。 | 05:10:37.112 UTC 提交 `a739f5bec98f4d80ac4e13e3d3d35fd6`，05:13:53.749 UTC 复验 `failed / generation_timeout`，无引用。 |

两条调查运行时并发检索收到 `429`，待调查退出后依次重试均为 `200`。两组重复片段各自有不同的
`path` 和 `source_url`。Wiki 链接锚点分别以 `WjrcdBfRAowOSmx0GpAcRwoCnBG` 和
`TibJdaPqcoxFcRx3UK8c3fEdnuf` 结尾。原件预期摘要仍采用代次 19、20 的采集回读证据。

调查的候选和已读证据只向模型提供编号、标题和片段内容，标题优先使用 `heading_path`。实测两个副本的
标题均为「第 1 页」，编号行正文完全相同。调查返回引用时才带回来源链接。这些记录确认了来源信息缺口，
超时原因仍待从回答端核对。后续可在调查中提供员工有权访问的来源标识或可选的来源范围，再用两个副本
同时在库的条件重跑。每一版需让回答正文引用对应 Wiki 文件块，并复验第 1 页、原始与内联下载、逐字节
一致、SHA-256 及匿名 `401`。

依次发起要求同时引用两个副本的短问题。首版 `3dffe52a64824276a5548e7c1ba0d1e9` 于
05:14:30.981 UTC 提交，05:16:24.630 UTC 复验；第二版 `90ffd401944c474a9ed16fbbd3f7968c` 于
05:16:36.508 UTC 提交，05:18:19.737 UTC 复验。两条均为 `failed / generation_timeout`，无引用。
持久化调用记录显示，四条调查均完成第一次 `decide` 和 `search_docs`，在第二次 `decide` 超时
（60.76 至 61.71 秒），没有读到可生成引用的证据。因此重复 Wiki PDF 的员工引用及引用原件下载仍未验收通过。

在同一代次用无云盘副本的 Wiki 专用 PDF 作当轮对照。05:19:59.084 UTC 提交
`a64ef3aedcc84dca9fc61f78715ad346`，05:21:13.372 UTC 复验为 `completed / answered`，回答引用 1
指向正确的 Wiki 文件块并包含 `RIVERCOPPER-WK-6938`。05:22:02.051 UTC 员工原文页、原件及内联
下载均为 `200`，定位第 1 页，两种下载的 SHA-256 均匹配原件，匿名下载 `401`，`/readyz` 为 `200`。

从指定 worktree 用 PowerShell 7 读取本机记录和复验已保存调查。读取时沿用原员工会话及审批范围。
已保存调查可以通过现有脚本重新读取，脚本只在没有对应 JSON 记录时发起新的调查。

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
foreach ($phase in 'v1','v2') {
    foreach ($mode in 'filename','compare') {
        $evidence = Get-Content -LiteralPath "$samples/wiki-duplicate-$phase-$mode.json" -Raw -Encoding utf8 | ConvertFrom-Json
        if (!$evidence.run -or $evidence.library_release -ne 'import-88ddad197d7e81ebc5585586d1a2225b') {
            throw "Missing investigation or release: $phase $mode"
        }
        [pscustomobject]@{
            Run = $evidence.run
            Status = $evidence.run_status
            Reason = $evidence.reason
            WikiRank = ($evidence.employee_search | Where-Object { $_.source_url -ceq $evidence.expected_wiki }).rank
            Citation = ($evidence.wiki_matches | Where-Object { $_.used_in_fact_block }).citation_id
        }
    }
}
& ./.venv/Scripts/python.exe "$samples/wiki-duplicate-verify.py" v1 filename
& ./.venv/Scripts/python.exe "$samples/wiki-duplicate-verify.py" v2 filename
```

05:16:58 UTC 工作台 `/readyz` 为 `200`，Wiki 核对出现 `original_unavailable`（`read` 阶段）。
worker 自动重试后，Wiki 于 05:17:46.284 UTC、云盘于 05:17:59.636 UTC 核对成功，两个来源均无当前错误、
未隔离。05:18:41.299 UTC 用代次 21 已保存调查 `431f80fcb187434ab8559a1933d32bd0` 复验 Wiki 专用 PDF
历史原件，员工下载 `200`、摘要匹配，匿名下载 `401`。

GitHub 来源计数仍为 0。运维需配置 GitHub App ID 和 worker 可读的私钥路径，安装管理员和仓库维护者
需提供获准的只读安装 ID、仓库、分支及目录。先测手动首发与定时更新，再核对固定 commit 引用和撤权恢复。
Webhook 需由运维及接收端维护者部署 GitHub 可达的 HTTPS 接收端并配置验签，由安装管理员订阅事件。
到位后测合法与错误签名、重复投递及乱序漏投后的收敛。AI Studio 需由运维配置 Access Token、获准库和
正数日预算，并由资料负责人确认图像可外发。到位后按 M2 交接测两版 OCR 任务、重启续查及员工原图。

独立临时 PostgreSQL 的后端 1,864 项通过（221.13 秒，7 条既有弃用提示），临时库已停止。
Ruff 检查与格式、mypy、前端 37 项单测、前端格式与生产构建通过。

#### M5 重复 PDF 的指定来源引用复验（2026-11-27）

从 `049ac28` 继续。工作台调查 API 可接受可选的 `source_key`。员工先在其有权使用的库中查找目标，
再用命中结果携带的来源键创建调查。工作台从已经返回的检索候选中只选取该来源的片段，并将选择保存到
调查检查点。相同请求 ID 改用其他来源会返回 `409`。筛选使用的来源键留在本机，模型提示继续使用
原有字段，两份 PDF 的标题沿用页标题。两份副本保持在原发布库。工作台复验时模型单次时限为 105 秒，
总调查时限为 270 秒。

| 样本 | 检索与实际调查 | 引用与原件 |
| --- | --- | --- |
| 首版 `PILOT-ATTACH-61` | 云盘第 1、Wiki 第 2。05:46:17.267 UTC 发起 `df913383fa0d468d862157d7ce13e1fa`，05:47:53.292 UTC 复验为 `completed / answered`。 | 回答正文使用 Wiki 文件块引用 1，链接以 `WjrcdBfRAowOSmx0GpAcRwoCnBG` 结尾。调查、引用、原文页和两种下载均 `200`，原文定位第 1 页。下载均为 1,773 字节，与本机原件逐字节一致。匿名下载 `401`。 |
| 第二版 `PILOT-ATTACH-74` | Wiki 第 1、云盘第 2。05:53:18.904 UTC 发起 `9ad6ead54688458ea3bb1994eae8e79d`，05:55:19.723 UTC 复验为 `completed / answered`。 | 回答正文使用 Wiki 文件块引用 1，链接以 `TibJdaPqcoxFcRx3UK8c3fEdnuf` 结尾。调查、引用、原文页和两种下载均 `200`，原文定位第 1 页。下载均为 1,773 字节，与本机原件逐字节一致。匿名下载 `401`。 |

两条复验均绑定代次 22 `import-88ddad197d7e81ebc5585586d1a2225b`。第二版 05:48:06.720 UTC 的
`44c19bc6642946868cf22e961c2d9b76` 已读到正确 Wiki 片段，但返回 `insufficient_evidence`。其
已读证据在 05:52:44.455 UTC 复验，员工链接、原文页和下载均 `200`，下载字节一致，匿名 `401`。
05:51:26.608 UTC 的金额提问 `d825e9363a934f6a8ed3f44ad17103ea` 返回 `invalid_answer`。

复验从指定 worktree 启动，保持云盘和 Wiki 两份副本在同一发布库内。脚本以员工身份用
`POST /api/search` 获取 PDF 编号的所有匹配结果，按预期 Wiki 锚点选中 `source_key`，然后提交
`POST /api/investigations`。通过已保存调查的 `citations/{id}`、`document`、`original`
和 `original?inline=1` 校验答复引用位置、原件下载和匿名拒绝。单纯打开调查的已读证据与
回答正文引用分别记录。

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
Get-ChildItem -LiteralPath $samples -Filter 'wiki-scoped-*.json'
# 如需重新发起两次付费调查：
& ./.venv/Scripts/python.exe "$samples/verify-scoped-pdf.py" v1 v2
```

05:57:13.886 UTC 工作台就绪接口为 `200`，代次仍为 22。云盘 05:54:24.083 UTC、Wiki
05:54:17.583 UTC 核对成功，两个来源均无错误、未隔离。

完整 M4 异常场景另行验收。本轮飞书自动审批在新建合成云端文档前拒绝该动作，要求明确授权具体样本，
源端未发生移动或删除。本机故障演练脚本 `D:/rag/.research_tmp/m5-source-samples/verify-live-feishu-faults.py`
使用真实合成 Wiki 子页、独立 PostgreSQL 和只读应用访问，在客户端各注入一次尾页中断与单文件下载失败。
脚本需在本机隐藏提示录入原应用密钥后运行。此前已有离线回归覆盖移动、移除候选、分页续抓和单项补抓，
本节不把离线结果记作真实租户实测。

后端共 1,865 项通过。PDF 解析用例单独进程跑 6 项，其余 1,859 项通过，另复跑了新增的来源范围
回归用例。首次全量进程在 Windows Docling 原生模型加载处崩溃，拆分后 PDF 用例通过。新增测试的创建
断言对齐既有 `201` 契约后复跑通过。Ruff 检查和格式、mypy、前端 37 项、前端格式和生产构建均通过。

#### M5 飞书真实移动、回收站与故障恢复（2026-11-27）

从 `479c5a1` 继续。用户授权在「M5 合成附件验收子页」创建「M5 故障验收 20261127」，
上传、移动测试 TXT，并在验完移动后将该 TXT 移入飞书回收站。目的页于 07:49:53.164 UTC 读到已保存。

| 阶段 | 飞书操作观察（UTC） | 采集、待审与发布（UTC） | 员工证据 |
| --- | --- | --- | --- |
| 新增基线 | 08:01:55.174，父页显示 TXT 上传完成。 | 08:02:22.281 采集，08:02:37.580 验证已解析，批次 `dc523fb2577b4bc1b3660b25a5904507`。显示新增、无移除；08:02:47.197 发布代次 23，`import-6d643755a6bc6506f8d737d298eb6070`。 | 08:02:59.829 检索第 1。 |
| 移动 | 08:16:11.587，确认同一 Wiki 空间内的指定目的子页。 | 08:17:05.256 采集，08:17:05.557 验证已解析，批次 `e3b7034f9b294b5586e421c758acde14`。文档 ID 和飞书链接相同，路径变更识别为更新，原件逐字节相同，无移除候选。08:17:20.839 发布代次 24，`import-1975811587e398b94028605ace108eb9`。 | 08:17:29.690 检索新位置第 1。 |
| 回收站 | 08:21:27.793，飞书确认只移除该 TXT，页面返回目的子页。 | 08:22:21.380 采集，08:22:22.329 验证已解析，批次 `a52052756844446c9b16988dec68f405`。只产生该 TXT 的移除候选；08:22:25.812 发布代次 25，`import-fd44678e5bd3ca36dcab254a406b1b36`。 | 08:22:35.583 当前检索该 TXT 为零。 |

三次完整清单指纹分别为 `db039ff6a45cce953cd44816342842804da7942db316c4331f6fb14140b0a12b`、
`2a6923bf71445ba3e586bcd01d8e395d435d740192ae7f2c01a9288c1eba3f0a` 和
`c8a1cc0fdf1b68af4e3dbeb3672eb2b9960e6caaabcf8c4e1624b41eff6a2c01`。
代次 24 员工调查 `7094a557bc2d45d4a336de1161155d3e` 完成回答并使用文件引用 1。
08:23:39.659 UTC 在代次 25 复验旧调查、引用、原文页和原件均 `200`，匿名原件 `401`。
历史下载与本机 24 字节文件逐字节一致，SHA-256 为
`6ffe196b1ce66336bb8b8bf54da587fdb9fee6840c3980ccb4558eb85e6fb5e5`。

用户单独运行真实 Wiki 故障脚本。客户端在独立 PostgreSQL 的一次扫描中注入两次请求失败。
第二页请求中断时，已保存 50 个子节点及页游标，保持上次成功批次。新的 worker 实例从同一游标续抓。
同一次扫描中，选定的 67 字节尾页 TXT 下载被阻断一次，已成功对象留在检查点，批次与上次核对时间未推进。
下一次核对补抓该 TXT，验证清单后清除错误和检查点，于 07:34:48.844 UTC 完成。脚本在最终断言报错；
用此前两条故障断言、独立数据库和原件库证据还原，五份文件的身份、路径、挂载及原件均一致，
52 个二进制节点和 51 个跳过项也一致。原有实现从 PostgreSQL JSONB 读回的字典字段顺序与首次扫描不同，
指纹因此变化，额外生成了一个内容完全相同的批次。

修复在计算指纹前按既有写入顺序构造字段，保留首次扫描时的既有指纹。现场恢复清单按该顺序重算，
与故障前指纹 `6b46259a25b911696ad3ef63a903b4e7ce25ea1a2d48ad40f1c1d2db8cc67670` 一致。
PostgreSQL 回归测试重建 worker，注入下载失败，再续抓同一份清单，确认继续使用既有批次。
这次飞书在线 worker 持续运行原进程，修复在独立回归验证通过，随下一次 worker 启动生效。

08:23:34.927 UTC 最终检查 `/readyz=200`。飞书 Wiki 最近核对 08:22:21.395 UTC，
云盘 08:20:43.307 UTC，均无错误、未隔离。本机 Git 忽略目录保存复验命令与证据。

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
Get-Content -Encoding utf8 -LiteralPath "$samples/wiki-live-faults-reviewed-66d9036f.json"
Get-Content -Encoding utf8 -LiteralPath "$samples/transactions/wiki-mutations.json"
& ./.venv/Scripts/python.exe "$samples/transactions/verify-wiki-move-history.py"
# 如需在现场再次注入故障，脚本只在本机隐藏提示读取 App Secret。
# & ./.venv/Scripts/python.exe "$samples/verify-live-feishu-faults.py"
```

独立 PostgreSQL 后端 1,865 项通过，含单独运行的 6 项文件格式测试。单独复跑 3 项飞书专项通过。
Ruff 检查及格式、mypy、前端 37 项、前端格式和生产构建均通过。

#### M5 飞书收尾与 AI Studio 上线前复核（2026-11-27）

从干净的 `codex/knowledge-ingestion`、`c7233ba` 续接。08:48:07 UTC 本机
`/readyz=200`，`m5-pilot` 为代次 25，云盘 08:46:28 UTC、Wiki 08:43:35 UTC
核对成功，均无错误、未隔离。当时仍在运行 03:25 UTC 启动的飞书 worker。

| 飞书检查 | 实测结果 |
| --- | --- |
| Wiki 原生表格第 1 行 | 08:38:33 UTC 员工检索第 1，以权限内的来源键发起调查 `a99f3230ef954786a42f9cc46fe2ac41`。08:40:05 UTC 确认为 `completed / answered`，金额、币种、日期、禁止事项均正确。回答正文使用该表第 1 行引用。引用、原文页、下载各 `200`，原文页含该行标记，下载 SHA-256 匹配采集原件，匿名下载 `401`。 |
| 重复 PDF 的网页选择来源 | 用 Chrome 登录员工工作台并选中 `m5-pilot`。调查表单有问题和模型控件，当前网页无来源选择。已有两版指定来源的 API 验收仍见上文。 |
| 重复 PDF 的网页自然语言 | 在代次 25 的调查表单分别要求引用 Wiki 内嵌附件，提交体未传 `source_key`。首版 `552f1d1a448a4c978f25f66edf330fb8` 于 08:42:30 UTC 为 `completed / insufficient_evidence`；第二版 `f5c2cbc8480b42799b8c2104f875e6af` 于 08:44:13 UTC 为 `failed / generation_failed`。两版均无正文引用。 |

**飞书重启及真实故障。** 已为忽略目录内的启动脚本保留原版备份。更新后的脚本记录新进程启动
UTC 和独立日志，并在返回前校验 `/readyz` 与 Wiki、云盘各一次启动后的成功核对。
以下命令在本机交互式 PowerShell 执行。Windows PowerShell 5.1 中，启动脚本自动调用本机 PowerShell 7。
两个脚本分别通过隐藏提示取得同一飞书 App Secret。
第二条仅在第一条成功后运行，且使用独立 PostgreSQL 和原件目录。

```powershell
$repo = 'C:/Users/ml/.codex/worktrees/knowledge-ingestion/rag'
$samples = 'D:/rag/.research_tmp/m5-source-samples'
& "$repo/indexes/m5-local-pilot/Connect-Feishu.ps1"
if ($?) {
    & "$repo/.venv/Scripts/python.exe" "$samples/verify-live-feishu-faults.py"
}
```

08:57:38 UTC 修复随新 worker 上线。Wiki 08:59:26 UTC、云盘 09:01:56 UTC 均完成启动后核对，
无错误、未隔离；探针于 09:01:56 UTC 记录 `/readyz=200`，试点仍为代次 25。
启动证据为本机 `m5-closeout-worker-20261127T090156Z.json`。故障脚本随后进入隐藏输入。

真实 Wiki 故障复验通过。09:02:29 UTC 在第二页注入网络失败，保存首批 50 个节点和游标，
随后从同一游标续抓。09:02:37 UTC 注入尾页 TXT 下载失败，保留两份已下载对象。
09:02:42 UTC 补抓该 TXT 后清除错误和检查点，原件 67 字节且摘要匹配。独立库沿用原批次
`0c0e4b2dd80e43a89b652748955d931a`，总批次数为 1。试点仍为代次 25，独立临时数据库已停止。
本机证据为 `wiki-live-faults-50426a90.json` 和 `wiki-fault-progress-50426a90.json`。

09:02:47 UTC 真实租户接口探针通过。重复 Wiki 读取命中缓存；独立客户端将本地缓存置为过期后，
再次请求真实飞书令牌接口并成功读取 Wiki。共两次令牌请求，证据为
`m5-closeout-feishu-edges-20261127T090247Z.json`。Wiki 三页和云盘一页清单均未发现快捷方式，
需补建合成快捷方式后继续验证。应用级撤权与恢复待明确原应用的测试范围和窗口，窗口需允许
Wiki、云盘及整个 `m5-pilot` 暂时受影响。

**AI Studio OCR。** 6 张 PNG 的 SHA-256 均与本机清单一致。08:38 UTC 试点库待处理图片为
0，当日 OCR 提交计数为 0；执行会话的 Process、User、Machine 环境未发现令牌，正在运行的
worker 无 OCR 库和预算参数。合成拍摄风格通知仍只覆盖合成输入。两版图片均未送往 AI Studio。
待确认两版图片可外发、目标库和正数日预算。现有启动脚本接受
`-PaddleLibrary $approvedLibrary -PaddleDailyBudget $approvedBudget`，使用已有的进程环境
或隐藏提示取得 OCR 令牌，并同时保留飞书配置。参数解析和只读健康探针已验证，联合启动
待凭据与许可。若批准 `m5-pilot` 且当日计数仍为 0，可先以预算 1 验证暂停，再在批准额度内
提高至 6。安排在首个 job ID 持久化后、首次轮询前重启；记录重启前后同一 job ID 和不变的
提交计数，再等同路径两版的解析、待审与发布。员工引用、原图 SHA-256、匿名拒绝和获准后的
成员撤回与恢复均待实测。

独立 PostgreSQL 上复跑两项 OCR 离线测试均通过，覆盖异步协议、同一 job ID 续查和预算等待。
临时实例已停止。离线测试以 `tests/test_directory_formats.py -k paddle` 复跑。

本轮原始证据和复验脚本均留在 `D:/rag/.research_tmp/m5-source-samples`。已有证据可只读回查，
以下两项复跑会发起真实调查：

```powershell
Set-Location -LiteralPath $repo
Get-ChildItem -LiteralPath $samples -Filter 'm5-closeout-*.json'
& ./.venv/Scripts/python.exe "$samples/verify-pdf-workbench.py" --controls-only
# 如需重新发起真实调查：
# & ./.venv/Scripts/python.exe "$samples/verify-m5-closeout.py"
# & ./.venv/Scripts/python.exe "$samples/verify-pdf-workbench.py" v1 v2
```

#### M5 重复 PDF 的员工网页来源选择复验（2026-11-27）

工作台为员工调查增加「选择来源」。在当前知识库内按文件名、编号或关键词查找，
同一 `source_key` 的多个命中只显示一次，飞书 Wiki 与云盘副本分别标示。
选中后调查提交并持久化该来源键。清除选择后恢复全库调查。

09:16:10 UTC 重启本机试点 Web 以加载新构建，`/readyz`、工作台与入口资源均返回
`200`。09:17:45 UTC 复核飞书 Wiki 和云盘均无错误、未隔离，`m5-pilot` 仍为代次 25。
浏览器实际登录员工账号，两版均先看到 Wiki 和云盘副本，再点选 Wiki，由工作台提交调查。

| 样本 | 浏览器调查结果 | 复核存档、引用与原件 |
| --- | --- | --- |
| 首版 | `1e0fddec90c84e308061a97f853828eb`，09:17:45 UTC `completed / answered`，正文只引用 Wiki。 | 09:21:16 UTC 复核通过，原文定位第 1 页。 |
| 第二版 | `e163d1d959c548f2b318ecf9067a4adc`，09:19:39 UTC `completed / answered`，正文只引用 Wiki。 | 首次回读原文页与下载短时返回 `503`。09:21:18 UTC 复核原调查通过，原文定位第 1 页，无需重发调查。 |

两版存档、引用详情、原文页、下载及内联下载均为 `200`，两种下载各与对应本机 PDF
逐字节一致，且匹配采集 SHA-256。匿名下载均为 `401`。自然语言单独区分副本沿用上节
未通过的结果。前端 38 项单测、格式检查及生产构建通过。

从 worktree 复验。第一条只读检查已保存调查。第二条会发起两次真实调查。

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
& ./.venv/Scripts/python.exe "$samples/verify-workbench-pdf-reads.py"
# & ./.venv/Scripts/python.exe "$samples/verify-pdf-workbench.py" v1 v2 --select-source
```

本机保存浏览器记录 `m5-closeout-pdf-workbench-20261127T091615Z.json` 和只读存档复核
`m5-closeout-pdf-workbench-reads-20261127T092118Z.json`。飞书浏览器打开专用合成 Wiki 根页及
子页均超时，快捷方式尚未补建。需在专用合成 Wiki 和云盘各添加一个指向既有合成资料的
快捷方式，再核对对象身份、挂载、链接和重复对象计数。应用级撤权及 AI Studio 外部条件沿用上节。

#### M5 自然语言来源区分复验（2026-11-27）

对已接入的飞书候选和已读证据补充固定来源类别，如飞书 Wiki 或飞书云盘。
模型提示仅增加类别名，租户域名、路径、附件锚点和来源键继续留在本机。
相同正文和页标题的两份合成 PDF 回归测试通过，Agent 与回答专项 80 项、Ruff、
mypy 和 Git 差异检查通过。

09:30:59 UTC 本机试点 Web 加载变更。代次 25 的网页先后提交两条仅含自然语言的调查，
两次提交均未传来源键。首版 `7fbc7c0eefd7467aa74fbb2ae05557da` 于 09:32:13 UTC、
第二版 `603e4438dece4f34bfeba181c194eb7d` 于 09:33:18 UTC 均为
`failed / generation_failed`。执行记录均只有第一次 `decide` 失败，未进入检索和读证据，
因此真实问答仍待复验。09:34 UTC 本机 `/readyz=200`，Wiki 与云盘均无错误、未隔离。
复查证据为本机 `m5-natural-source-reads-20261127T093408Z.json`。

合成附件子页可打开 `Add Shortcut To`，已显示专用 `EvidenceRAG M5 合成 Wiki 验收` 空间。
浏览器控制连接在提交前中断。09:34 UTC 两来源最近采集均未出现一份原件对应多个挂载。

#### M5 飞书 Wiki 快捷方式去重复验（2026-11-27）

在专用合成 Wiki 的 Homepage 下确认添加附件子页的快捷方式。09:46:07 UTC
复核真实采集批次 `34f3c6e5d747400fbfd9f918eedcef9d`。与快捷方式前批次
`a52052756844446c9b16988dec68f405` 对比，仍为 7 个对象，全部解析就绪。
其中 1 份原生文档和 3 份 PDF 各保留原挂载并增加一个指向快捷方式节点的挂载，
两条链接不同，附件块锚点一致。7 个对象的身份及原件 SHA-256 与上批一致，
本机存档重新计算的 SHA-256 也全部匹配。

`/readyz=200`，Wiki 和云盘均无错误、无断点、未隔离。本次仅核对采集，
`m5-pilot` 仍为发布代次 25。云盘采集 4 个对象，仍待在专用云盘文件夹
添加指向既有合成文件的快捷方式后复验。应用级撤权窗口及 AI Studio 外发、
目标库、预算和本机凭据仍待确认。

从 worktree 重跑只读核验。脚本及证据
`m5-wiki-shortcut-20261127T094607Z.json` 保存在本机 Git 忽略目录。

```powershell
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/verify-live-wiki-shortcut.py'
```

#### M5 云盘快捷方式与应用停用基线（2026-11-27）

09:58:34 UTC，云盘仍在批次 `be846cc135bb41a1be886aab8b9763a5`。
4 个对象全部解析就绪，本机原件 SHA-256 匹配，未观察到新增快捷方式。
用户授权打开专用测试文件夹。自动审批拒绝飞书主页和专用文件夹直达链接，
缘于浏览器出站权限按整个租户域名授予。仍需在专用文件夹为既有合成 PDF 添加快捷方式，
然后取新批次核对对象数、两个挂载 ID、同一目标链接及原件摘要。
只读基线为 `m5-drive-shortcut-20261127T095834Z.json`。

本机登记的同一试点应用覆盖 `m5-pilot` 的飞书 Wiki 与云盘各一个来源。
09:57:03 UTC，两个来源均健康，员工两版历史调查、引用、原文页与下载全部为 `200`，
下载 SHA-256 均匹配。尚未执行应用级停用。需租户管理员确认应用无其他业务依赖并批准短时
演练窗口。源端停用后让 worker 核对两来源并记录隔离和员工 `403`；恢复应用后让 worker
重新验证两来源，再解除本机隔离并复核历史原件。演练期间不发布接入批次，解除隔离按现有实现推进代次。
基线证据为 `m5-feishu-app-baseline-20261127T095703Z.json`。

从 worktree 执行。脚本、基线和后续原始记录均在本机 Git 忽略目录。

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
& ./.venv/Scripts/python.exe "$samples/verify-live-drive-shortcut.py" --baseline
& ./.venv/Scripts/python.exe "$samples/verify-feishu-application-access.py" baseline
# 添加云盘快捷方式并采集后，去掉 --baseline 重跑快捷方式核验。
# 经授权在飞书停用及恢复应用后，分别用 revoked、recovered 重跑应用验收。
```

#### M5 飞书重复 PDF 自然语言验收补测（2026-11-27）

09:56:55 UTC，第二版从真实工作台以员工身份提交纯自然语言问题，未携带
`source_key`。调查 `c928b3c62d854bd1bec2bed094c03cc0` 完成为 `answered`，
回答仅引用目标 Wiki 附件。引用详情、原文第 1 页和下载均为 `200`，下载摘要匹配，
匿名下载为 `401`。首版两次工作台调查分别为 `generation_timeout` 和 `invalid_action`。
在同一试点调查接口用分步自然语言提示重复首版，调查 `30407461f1f448749476820ab7f3e141`
仍为 `generation_failed`，未通过。

补测中途，试点数据库于 09:59:48 UTC 停机，员工登录出现 `503`。用相同数据目录和
回环端口 55438 恢复 PostgreSQL，10:04:38 UTC 日志确认接受连接。
截至 10:06:49 UTC，`/readyz=200`，Wiki 与云盘均已在恢复后重新核对，
无错误、未隔离，发布代次仍为 25。

本机记录为 `m5-closeout-pdf-workbench-20261127T095217Z.json`、
`m5-closeout-pdf-workbench-20261127T095728Z.json` 和
`wiki-natural-v1-30407461f1f448749476820ab7f3e141.json`。从 worktree 复核已有首版调查
无需新建，可运行：

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
& ./.venv/Scripts/python.exe "$samples/verify-scoped-pdf.py" v1 --natural --resume=30407461f1f448749476820ab7f3e141
```

#### M5 飞书云盘文件快捷方式验收（2026-11-27）

经用户确认租户域名访问范围后，在专用「EvidenceRAG 测试资料」文件夹给一份
既有合成 PDF 添加同文件夹快捷方式。飞书显示新入口和原入口都指向该 PDF。
10:13:51 UTC 请求云盘立即核对，返回 `204`。10:13:58 UTC 完成批次
`59e9d05a540946c4bf6b1920ff77b4a4`。对比基线
`be846cc135bb41a1be886aab8b9763a5`，仍为 4 个对象且全部就绪。
目标 PDF 保留原挂载并增加一个不同 ID 的挂载，两个挂载使用同一原件链接。
4 个对象的身份与摘要都未变，重新计算本机原件的 SHA-256 全部匹配。
10:15:37 UTC 复查 `/readyz=200`，云盘与 Wiki 均无错误、未隔离，发布代次仍为 25。

复验原始证据为 Git 忽略目录里的 `m5-drive-shortcut-20261127T101402Z.json`。
从 worktree 重跑只读核验：

```powershell
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/verify-live-drive-shortcut.py'
```

尝试打开飞书企业管理后台时，自动审批拒绝了对该后台的访问。
应用级停用和恢复仍待用户明确授权操作该后台、确认没有其他业务依赖并给出停用窗口。

#### M5 应用级撤权演练窗口复核（2026-11-27）

用户给出 10 分钟窗口，按本机 UTC 记录为 10:16:55–10:26:55。10:17:28 UTC
复查停用前基线，两项飞书来源健康，两版员工调查、引用、原文页和下载均为 `200`，
下载摘要与原件一致。证据为 `m5-feishu-app-baseline-20261127T101728Z.json`。

自动审批再次拦截飞书企业管理后台，理由是尚未明确确认试点应用无其他业务依赖。
截至该次复核，未对应用状态、资源授权或试点发布执行变更。

用户随后明确确认该应用无其他业务依赖，授权进入管理后台只停用和恢复
`EvidenceRAG 试点`。管理后台跳转到租户域名时被自动审批拦截，用户补充授权跳转后，
打开和绑定管理页面的浏览器操作均超时，尚未看到应用停用及重新启用控件。
因无法在剩余窗口内验证恢复操作，没有停用应用。

10:22:30 UTC 的员工访问基线再次通过，证据为
`m5-feishu-app-baseline-20261127T102230Z.json`。10:25:13 UTC，`/readyz=200`，
Wiki 和云盘均无错误、未隔离，发布代次 25。下次先打开并确认后台能操作目标应用，
再安排停用窗口。

#### M5 飞书管理后台连接排障（2026-11-27）

把内置浏览器创建标签、导航和读取页面拆开。空白标签创建正常，
访问飞书管理入口后导航返回，但第一次读取页面仍超时。重建连接后按同一标签号绑定，
确认已进入租户的飞书管理后台。随后从 `Workplace → App Management` 打开应用管理页，
在搜索框提交 `EvidenceRAG 试点`。此后自动审批拒绝读取完整应用列表，
因为可能包含其他应用的管理信息。下一步需由用户在已打开的页面进入该目标应用的配置页，
再核对停用及恢复入口。前一个演练窗口已结束，本次未更改应用开关。

用户随后授权读取目标应用配置页定位开关，并允许确认恢复入口后开始新的十分钟窗口。
本机已核对该应用 ID 与试点 Wiki、云盘登记一致。内置浏览器恢复原标签、创建空白标签和
连接浏览器均超时，未能核对开关和恢复入口。窗口尚未开始，应用开关未操作。

10:41:38 UTC 本机基线通过，两项来源健康，两版员工历史调查、引用、原文页和下载
均为 `200`，原件摘要匹配。证据为 `m5-feishu-app-baseline-20261127T104138Z.json`。

#### M5 Windows 内存与飞书浏览器超时排障（2026-11-27）

本机 Windows System 日志的 `Resource-Exhaustion-Detector` 事件 2004 与试点 PostgreSQL
日志时间一致。两个事件的提交上限都是 47.59 GiB，系统提交量曾接近上限。

| UTC | 系统提交额度 | 实际影响 |
| --- | --- | --- |
| 09:59:31.749 | 已用 99.48%，余约 255 MiB | 09:59:39 起 PostgreSQL 多次因 Windows 1455 无法连接共享内存，子进程出现 `0xC000012D`，09:59:48 停机。员工登录随后返回 `503`。同一分钟 Windows Application 事件 1000 记录 `ChatGPT.exe` 异常，具体浏览器控制调用与该异常的因果链未取得。 |
| 10:32:11.892 | 已用 99.96%，余约 21 MiB | PostgreSQL 创建连接进程及重连共享内存遇到 1455，10:32:31 进入崩溃恢复，10:32:35 自动恢复连接。该时段浏览器操作也不稳定。 |

事件里的高提交量包含 WSL 和多个 Python 进程。10:49 UTC 采样时系统分页文件
`AutomaticManagedPagefile=False`，已有分页文件；提交额度用量为 40.57 / 47.59 GiB。
这是 Windows 系统提交额度问题，查看物理内存余量时要同时看 `CommittedBytes` 和
`CommitLimit`。原 PostgreSQL 日志继续保存在忽略目录
`D:/rag/.research_tmp/m5-pg-physical-b45f03f6/` 的
`postgres-55438-20261127T050012Z.log` 与 `feishu-closeout-pg-20261127T100437Z.log`。

**区分浏览器和模型超时。** 同一次接入排障中，先创建空白标签，再单独导航，能完成飞书
管理后台跳转。首次读取页面超时后，按原标签号重新绑定曾成功；使用同一标签继续进入
应用配置。随后故障扩大到创建空白标签与连接内置浏览器，超时发生在读取飞书页面之前。
10:49–10:50 UTC 三个飞书域名的系统 DNS、TCP 443 和 TLS 1.3 握手均成功。系统提交
额度余量恢复至约 7–8 GiB，10:33 UTC 后未发现新事件 2004，空白标签仍超时并重置控制
会话。Windows 内存耗尽可以解释两次试点数据库故障，是同一时段桌面不稳定的风险因素。
目前只能定位持续超时发生在内置浏览器控制链路，尚无专用浏览器错误日志确定其内部原因。
管理页的自动审批拒绝会明确给出原因，按权限提示处理。调查存档中的
`generation_timeout` 则按生成步骤和模型侧响应排查。

**可复用步骤**

1. 先记录 UTC、失败步骤及最近一次已观察到的状态。浏览器先试空白标签，再将目标导航与
   页面读取分开。导航已返回时优先用原标签号恢复，涉及外部变更时先查明是否已经生效。
   空白标签也超时时，先恢复或重建内置浏览器控制会话，再复测目标页的只读状态。
2. 同时查本机提交用量、事件 2004、`/readyz` 和 PostgreSQL 原日志。高压时错开本次
   批量 Chromium、解析和 WSL 工作负载。若长期逼近上限，再结合磁盘空间评估分页文件设置。
3. 遇到实际停机且已释放提交额度时，用交接中确认的原数据目录和回环端口 55438 启动
   PostgreSQL。09:59 事故后已按此法在 10:04:38 恢复连接。复查 `/readyz`、
   两个飞书来源及员工历史原件后再继续验收。10:49:12 的只读检查为 `/readyz=200`，
   两来源无错误、未隔离，发布代次 25。
4. 先确认应用状态页和重新启用入口可稳定读取，再开始已授权的十分钟停用窗口。
   当前窗口未开始，`EvidenceRAG 试点` 仍保持启用。

在 PowerShell 中只读复核系统提交额度和最近的内存耗尽记录：

```powershell
Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory |
    Select-Object CommittedBytes, CommitLimit, AvailableBytes
Get-WinEvent -FilterHashtable @{
    LogName = 'System'
    ProviderName = 'Microsoft-Windows-Resource-Exhaustion-Detector'
    Id = 2004
} -MaxEvents 6 | Select-Object TimeCreated, Id
```

#### M5 首版 PDF 自然语言证据复核（2026-11-27）

10:55:40 UTC，员工首版调查 `13b00e74e8bc46e8bb8c22191066a533` 在代次 25 使用自然语言
指定飞书 Wiki，未提交 `source_key`。独立检索对照中云盘副本排第 1，Wiki 副本排第 2。
调查成功检索并实际读取了证据 2，地址与预期的飞书 Wiki 附件一致。随后一次模型
`decide` 失败，调查终态是 `generation_failed`，答案验收仍待补。

10:57:00 UTC 员工回读同一调查，调查、证据详情、原文第 1 页及原件均为 `200`。
附件逐字节匹配首版样本，SHA-256 一致，匿名下载为 `401`。
证据留在 Git 忽略目录里的 `wiki-natural-v1-evidence-13b00e74e8bc46e8bb8c22191066a533.json`。

10:53:30 UTC 的应用停用前基线通过。重新连接已授权的内置浏览器应用页仍超时，
停用窗口尚未开始，试点应用保持启用。若改用现有 Chrome 登录会话，须先取得该会话
的明确授权，应仅打开目标应用配置页。

11:02 UTC 已获准使用现有 Chrome 登录会话操作该目标应用。浏览器工具未发现 Chrome 连接，
宿主 Windows 确认 Chrome 未运行，自动审批拒绝由工具启动可能恢复其他标签的 Chrome。
需用户在本机打开 Chrome，之后只连接目标配置页。最后一次内置浏览器重连仍超时。
本机 `/readyz=200`，云盘和 Wiki 均无错误、未隔离，代次 25。停用窗口尚未开始。

#### M5 Chrome 接入与 DNS 复核（2026-11-27）

用户打开 Chrome 后，工具创建目标应用标签，导航返回 `net::ERR_NAME_NOT_RESOLVED`。
同一轮在宿主 Windows 上用 `Resolve-DnsName` 和系统解析器复查，租户域名
`tcnu9vohasqm.feishu.cn` 都返回 8 个地址，官方入口 `www.feishu.cn` 都返回 6 个地址。
随后通过 Chrome 工具打开官方入口，以及按目标 URL 连接现有标签，均在返回页面状态前
超时并重置工具会话。复查时宿主系统 DNS 可用，Chrome 导航报错和浏览器工具连接超时
分别发生在不同步骤，现有证据无法确定两者是否同因。

遇到浏览器域名解析错误时，在宿主分别查询目标租户和官方入口，记录 Chrome 的导航错误
与连接超时各自发生在哪一步。若宿主能解析，先在现有 Chrome 登录会话打开目标应用页，
确认可显示及恢复入口可用，再开始停用窗口。本轮保留现有 DNS 和代理配置。

11:10:29 UTC，停用前基线再次通过。两项飞书来源健康，两版员工历史调查、引用、原文页
和原件下载均为 `200`，SHA-256 一致，发布代次仍为 25。证据留在忽略目录
`m5-feishu-app-baseline-20261127T111029Z.json`。停用窗口尚未开始，应用未操作。

```powershell
Resolve-DnsName tcnu9vohasqm.feishu.cn -Type A -DnsOnly
[System.Net.Dns]::GetHostAddresses('tcnu9vohasqm.feishu.cn')
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/verify-feishu-application-access.py' baseline
```

#### M5 目标标签连接及首版 PDF 补测（2026-11-27）

用户已在本机 Chrome 打开授权的试点应用配置页。按用户给出的精确 URL 绑定现有标签，
以及单独连接 Chrome 控制接口，均超时并重置工具会话。自动审批拒绝新建空白标签
和通过 PowerShell 查浏览器窗口，原因分别是页面范围及操作方式超出当前授权。
继续操作的条件是浏览器控制端能读取目标页并确认重新启用入口。应用未操作，
十分钟停用窗口尚未开始。

11:14:19 UTC 首版自然语言调查 `60c1aa0c4dc34932a4eb52d3a5ee31fd` 结束。
请求未传 `source_key`，检索和 `read_passage` 都完成，最后一次 `decide` 返回
`generation_timeout`，从调查提交到终态约 181 秒，未生成最终答案及引用。
证据为忽略目录中的 `wiki-natural-v1-60c1aa0c4dc34932a4eb52d3a5ee31fd.json`。
该次调用超时发生在试点模型生成阶段，独立于飞书管理页面的浏览器控制故障。

```powershell
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/verify-scoped-pdf.py' v1 --natural
```

#### M5 Chrome 标签引用与域名授权（2026-11-27）

按 URL 绑定现有标签仍超时。用户在 Codex 中直接引用已打开的目标应用标签后，浏览器
成功定位到它，随后在读取内容前返回 `tcnu9vohasqm.feishu.cn` 域名授权被拒绝。
这次明确到达域名授权步骤，需在当次浏览器权限提示中放行该租户域名。管理操作仍限定为
`EvidenceRAG 试点` 的停用和恢复，尚未开始演练。

Windows 诊断中，CLI 的 `codex app-server daemon version` 返回 socket 拒绝连接
（10061），C 盘剩余 2.68 GiB。该命令检查的是 CLI 管理的本地守护进程，尚无证据表明
这解释了浏览器超时。排障时分别记录 CUA 超时、浏览器域名授权拒绝和 CLI 守护进程异常。

11:22:03 UTC 本机停用前基线仍通过，两个来源健康，两版员工历史调查、引用、原文页和
原件均为 `200`，摘要一致，代次 25。证据为忽略目录中的
`m5-feishu-app-baseline-20261127T112203Z.json`。

11:25:38 UTC，补测首版自然语言金额询问（未传 `source_key`），调查
`39f64eccbda64240a0556af1299f39fa`。首次模型决策完成，随后 `search_docs`
返回 `retrieval_failed`，终态为 `budget_exhausted`，未产生答案和引用。
此轮改问合成 PDF 的补贴金额，保留要求打开并引用飞书 Wiki 内嵌附件的条件。
复验脚本及证据 `wiki-natural-v1-39f64eccbda64240a0556af1299f39fa.json`
继续保存在 Git 忽略目录。

```powershell
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/verify-scoped-pdf.py' v1 --natural --allowance
```

#### M5 已保存的浏览器域名拒绝（2026-11-27）

11:36–11:38 UTC，用户在聊天中再次允许访问。通过用户引用的原 Chrome 标签重试后，
浏览器在读取页面前返回已保存的用户网站权限或受管策略拒绝，未再次弹出授权提示。
先由用户在桌面端「设置 → 电脑使用 → Chrome → 管理」核对域名阻止列表。若
`tcnu9vohasqm.feishu.cn` 在其中，只移除这一项，再按提示对该域名授权。如果是
受管策略拒绝，需由工作区管理员处理。若域名已允许但旧聊天仍报拒绝，按官方帮助文档
由用户在新聊天中重新引用目标标签并授权，现有聊天和证据继续保留。

应用未操作，十分钟演练窗口尚未开始。11:38:08 UTC 本机停用前基线通过，两项来源
健康，两版员工历史调查、引用、原文页和原件下载均为 `200`，SHA-256 匹配，发布代次 25。
原始证据为忽略目录中的 `m5-feishu-app-baseline-20261127T113808Z.json`。

#### M5 域名未列入阻止列表时接续（2026-11-27）

用户已确认 Chrome 电脑使用设置的阻止列表里没有该租户域名。只读检查未发现 Windows
本地托管要求文件，用户配置中也未发现匹配该域名的拒绝项或全局拒绝项。当前无法确定
旧聊天的拒绝来自哪里。依官方帮助的排障方式，由用户在同一 Chrome 配置文件中保留
试点应用标签，在一个新 Codex 聊天中引用这个标签，并按浏览器提示重新批准。如果新聊天
仍明确报受管策略拒绝，交由工作区管理员核查，保留现有应用状态。

工作树为 `C:/Users/ml/.codex/worktrees/knowledge-ingestion/rag`，分支
`codex/knowledge-ingestion`。接续只执行 `EvidenceRAG 试点` 的应用级演练：
先复查本机基线并确认飞书重新启用入口，再开始十分钟窗口。停用后执行 `revoked`
检查，取到隔离和员工访问结果后立即重新启用，执行 `recovered` 检查。当前未停用应用。
三阶段使用同一个 Git 忽略目录中的验证脚本。

```powershell
$verify = 'D:/rag/.research_tmp/m5-source-samples/verify-feishu-application-access.py'
& ./.venv/Scripts/python.exe $verify baseline
# 确认已在飞书停用后运行
& ./.venv/Scripts/python.exe $verify revoked
# 确认已在飞书重新启用后运行
& ./.venv/Scripts/python.exe $verify recovered
```

用户通过 `@Chrome` 和精确 URL 重试。Chrome 未匹配到该 URL 的现有标签，随后
尝试在指定 Chrome 打开同页时，浏览器在发出网络请求前返回已保存的网站权限或受管
策略拒绝。应用未操作。11:45:20 UTC 本机再次通过基线，证据为忽略目录中的
`m5-feishu-app-baseline-20261127T114520Z.json`。如果选择由租户管理员手动切换应用，
可在双方准备就绪后进行同一十分钟演练。由管理员确认重新启用入口并掌握截止时间，
由本机执行者验证隔离、员工访问和恢复。

#### M5 飞书应用级撤权与恢复实测通过（2026-11-27）

租户管理员在已有飞书管理页手动停用并重新启用唯一获准的 `EvidenceRAG 试点` 应用。
在收到停用及重新启用两次确认后分别触发本机核对。飞书开关的精确服务端时间未取得，
下表为本机接口和 PostgreSQL 审计的 UTC 时间。

| 阶段 | 本机证据 | 员工访问与发布状态 |
| --- | --- | --- |
| 停用前 | 11:46:59 完成基线。就绪检查 `200`，Wiki 和云盘健康、未隔离。 | 两版保存调查、引用、原文页、原件均为 `200`，原件 SHA-256 均匹配，发布代次 25。 |
| 停用后 | 11:48:56 收到两项核对请求。Wiki 于 11:48:57.934、云盘于 11:48:58.523 进入隔离。两项列举阶段均记录 `feishu_app_revoked`。 | 11:49:00 复验两版调查、引用、原文页、下载全部为 `403`，代次仍为 25。 |
| 重新启用后 | 11:49:42–43 发起两项核对。Wiki 11:49:55.893、云盘 11:50:00.796 核对成功。11:50:01 分别解除隔离，随后两项均健康。 | 11:50:03 复验两版四类入口全部恢复 `200`，下载 SHA-256 均匹配。同一活动发布仍生效，两次解除隔离将代次推进至 27。 |

原始证据留在 `D:/rag/.research_tmp/m5-source-samples/`。文件分别为
`m5-feishu-app-baseline-20261127T114659Z.json`、
`m5-feishu-app-revoked-20261127T114900Z.json`、
`m5-feishu-app-recovered-20261127T115003Z.json` 和
`m5-feishu-app-audit-20261127T115003Z.json`。审计从同一数据库只读补查，事件名为
`feishu.source.access_unverified` 与 `feishu.source.restore`。原验证脚本在忽略目录中
已改用完整事件名，三阶段命令见上节。两次解除隔离期间没有发布新批次。

#### M5 首版重复 PDF 纯自然语言补测通过（2026-11-27）

11:52:37 UTC 在同一个本机工作台的调查 API 以员工身份提交，沿用第二版通过的自然语言
提问，只替换合成样本编号，未传 `source_key`。独立检索对照中云盘重复副本第 1，Wiki
目标副本第 2。代次 27 的调查 `0145d2d7dea84451888e3df16987e83d` 于 11:55:09 UTC
完成为 `answered`，逐字返回正确的 Reference 行，回答正文只使用引用 2，目标为
Wiki 内嵌附件。调查、引用、原文第 1 页、原件下载及内联原件均返回 `200`，
原件逐字节及 SHA-256 均匹配，匿名下载返回 `401`。

首版自然语言证据为忽略目录中的 `wiki-natural-v1-0145d2d7dea84451888e3df16987e83d.json`。
第二版纯自然语言及两版网页显式选择来源的既有通过记录继续有效。以下命令只读回查这次
调查，保留已有调查编号，无需新建。

```powershell
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/verify-scoped-pdf.py' v1 --natural --workbench-question --resume=0145d2d7dea84451888e3df16987e83d
```

#### M5 飞书收尾清单复核（2026-11-27）

本轮飞书收尾项均有通过记录。按完整 M4 真实租户清单回查，Wiki 节点列表真实探针走过
3 页，云盘文件夹探针仅返回 1 页。真实飞书云盘第二页及游标续取仍待验证，单页清单、
文件快捷方式和云盘撤权恢复的证据可沿用。分页计数见忽略目录中的
`m5-closeout-feishu-edges-20261127T090247Z.json`。

11:57:36 UTC 本机基线通过，两个来源健康，两版员工调查、引用、原文页、原件均为
`200`，SHA-256 匹配，发布代次 27。证据为
`m5-feishu-app-baseline-20261127T115736Z.json`。

#### M5 云盘跨页探针与试点恢复（2026-11-27）

11:59:44 UTC，试点 PostgreSQL 日志记录进程异常 `0xC000012D`、共享内存创建失败
`1455` 后停机。随后检查端口 55438 无响应，本机 `/readyz` 返回 `503`。
12:06 UTC 用原数据目录在同一个回环端口启动 PostgreSQL。12:06:50 UTC 基线通过，
Wiki 和云盘均健康，两版员工历史调查、引用、原文页和原件均为 `200`，SHA-256 匹配，
发布代次 27。恢复日志为 `feishu-paging-pg-20261127T120631Z.log`，基线证据为
`m5-feishu-app-baseline-20261127T120650Z.json`，均留在原 Git 忽略目录。

新增忽略目录内的只读探针 `verify-live-drive-pagination.py`。对原试点云盘文件夹先按
`page_size=50` 取得对照，再按 `page_size=1` 调用同一真实接口。首个检查点在测试进程
中序列化，再用已有采集代码恢复并核对请求带回同一游标，遍历结果与正常页大小对照
逐项一致才通过。探针保持现有样本、发布和 worker 配置。使用替身响应已验证三页、
检查点与去重断言，真实验证待使用原试点凭据执行。

```powershell
& 'C:/Users/ml/.codex/worktrees/knowledge-ingestion/rag/.venv/Scripts/python.exe' 'D:/rag/.research_tmp/m5-source-samples/verify-live-drive-pagination.py'
```

#### M5 飞书云盘真实跨页续取通过（2026-11-27）

12:09:37 UTC，已发布的试点应用在真实租户对原专用云盘文件夹完成复验。正常
`page_size=50` 返回 1 页。探针用 `page_size=1` 得到 5 页，首 4 页均返回续页游标，
第 5 页正常结束。保存首个检查点后，重新进入同一采集遍历逻辑，确认第二次请求使用飞书
首个响应中的同一游标。最终 5 个挂载对应 4 个唯一对象，其中包含既有的文件快捷方式。
与正常页大小的对照逐项一致，重复挂载计数为 0。

探针只改本次请求的页大小，检查点在探针进程内重载。试点 worker 及其配置和发布未变。
复验命令见上节。原始证据为忽略目录中的
`m5-feishu-drive-pagination-20261127T120937906410Z.json`，不保存游标或令牌值。
12:10:05 UTC 再次核对试点健康，两项来源未隔离、无错误，两版员工保存调查、引用、
原文及下载均为 `200`，下载 SHA-256 匹配，发布代次 27。证据为
`m5-feishu-app-baseline-20261127T121005Z.json`。此前飞书真实租户清单的云盘跨页缺项已关闭。

#### M5 飞书验收结项与当前工作树回归（2026-11-27）

截至本次核对，M4 清单对应的飞书真实租户场景均有通过证据。云盘和 Wiki 的
首发与更新、文档表格与附件、真实分页、改名与移动、快捷方式去重、真实令牌刷新、
断点续抓与批次幂等、资源及应用撤权和恢复均沿用以上实测。员工侧通过 Wiki 表格行、
两版 PDF 的显式网页选源和纯自然语言区分副本，以及原文页、原件摘要和匿名拒绝检查。
云盘跨页的证据在上节。

在当前 `codex/knowledge-ingestion` 工作树对飞书、目录接入及调查回归补跑。
独立 PostgreSQL 后端 89 项通过，含 3 项飞书专项、8 项目录接入、41 项 Agent 和
37 项调查及生命周期用例，0 失败、0 跳过。前端 38 项单测、格式检查和修改过的
Python 文件 Ruff 检查均通过。飞书工作台及 M5 联合接入两项 Chromium 工作流通过。
复验后独立测试实例已停止。12:19:26 UTC 本机试点基线通过，Wiki 与云盘健康，
员工两版历史调查、引用和原件仍可访问，发布代次 27。

后端与 Chromium 的 JUnit 结果以及本机基线均留在 Git 忽略目录
`D:/rag/.research_tmp/m5-source-samples/`，文件为
`m5-feishu-final-pytest-20261127.xml`、`m5-feishu-final-playwright-20261127.xml` 和
`m5-feishu-app-baseline-20261127T121926Z.json`。按 M4 交接配置独立库与离线依赖后，
从知识接入 worktree 运行：

```powershell
& ./.venv/Scripts/python.exe -m pytest tests/test_feishu_ingestion.py tests/test_directory_ingestion.py tests/test_agent.py tests/test_investigations.py tests/test_investigation_lifecycle.py
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run test:pilot -- --grep 'Feishu workbench|M5 joint intake pilot'
```

提交前在独立 PostgreSQL 复跑全量 pytest，1,866 项通过，无失败或跳过，7 条依赖弃用提示。
Ruff 检查及格式、mypy、前端格式、38 项单测和生产构建通过。构建报告既有 Zod 注释告警。
全量后端 JUnit 为同一忽略目录中的 `m5-feishu-commit-pytest-20261127.xml`。

#### M5 AI Studio OCR 上线前复查（2026-11-27）

从 `75cd2619120a6a285ed7efa49c4c34ef8358942e` 续接 `codex/knowledge-ingestion`，工作树起始干净。
12:36:13 UTC，本机 `/readyz` 返回 `200`，`m5-pilot` 发布代次为 27，飞书 Wiki 和云盘
均无错误且未隔离。PostgreSQL 中 2026-11-27 UTC 的 OCR 提交计数为 0，待处理图片为 0。
执行会话的 Process、User、Machine 未发现 OCR 令牌，现有飞书 worker 无 OCR 库和预算参数。

两版各三张合成 PNG 均与本机清单的 SHA-256 一致。已目检两版，其中各有一张四列、两行数据的表格。
原件、逐文件摘要和试点预检证据 `m5-ocr-preflight-20261127T123613Z.json` 留在
Git 忽略目录 `D:/rag/.research_tmp/m5-source-samples/`。在知识接入 worktree 运行以下只读复验：

```powershell
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/verify-m5-ocr-preflight.py'
```

待授权两版合成图片外发、目标库与正数日预算，并在本机配置令牌。随后验收同来源同路径的首发与更新、
实际解析及布局、已持久化任务重启续查、日预算暂停和恢复、员工引用和原图摘要以及匿名拒绝。
员工库成员撤权和恢复需单独获准。真实手机拍摄件仍待补测。

#### M5 AI Studio OCR 真实首发、更新与续查（2026-11-27）

经用户批准，将两版共六张合成 PNG 发往 AI Studio。沿用 `m5-pilot`、同一个目录来源
`aadddf52d1904231a136c420273488a2` 和三条相对路径。共用 worker 使用 `PaddleOCR-VL-1.6`，
库开关为 `m5-pilot`，本机隐藏输入凭据。时间均为 UTC。

| 版本 | 批次及建批时间 | 三份待审均已解析 | 发布时间及代次 |
| --- | --- | --- | --- |
| v1 | `88a7570260bc4fff8d3dfd33a4e292d4`，12:51:28.012 | 12:56:42.358，三份新增 | 12:57:16.974，28，`import-9d3896066209078dc3e7e8410121c61d` |
| v2 | `446d90b041f94db887ed23077a687f2f`，12:57:19.090 | 13:00:22.954，三份更新 | 13:02:25.135，29，`import-dbad552e866d5f0ac8bb03913ac03f5a` |

| 样本 | v1 真实 job ID / 修订前缀 | v2 真实 job ID / 修订前缀 |
| --- | --- | --- |
| 截图 | `119782142571388928` / `a838c8932b04` | `119783618055708672` / `4dbd96e30ee3` |
| 拍摄风格通知 | `119783410457985024` / `49a991fe8a0a` | `119783877879607296` / `7b5b00976d6a` |
| 表格 | `119782663861915648` / `8a2236384cc8` | `119784136669335552` / `f4bb61724378` |

六份金额、币种、数量、单位、日期和否定词均与原图一致。两版截图和通知均返回五行两列
HTML 键值表，表格样本均返回四列、表头及两个数据行，逐单元格和行列顺序匹配。每版三类图片
分别保留 3、2、4 个版面矩形，均在对应原图内。资料管理的六份原件和本机样本摘要一致。

12:51:29.341 读到首个真实 job 已持久化。停止 worker 后查到远端状态为 `running`。
12:51:31.611 新 worker 就绪，OCR 提交计数仍为 1。12:51:34.523 新进程首次轮询同一 job，
12:51:54.496 取回结果。12:52:32.663 观测到 `paddle_daily_budget`，提交仍为 1。
12:52:32.906 将 worker 预算提高到获准的 6，后续任务继续。v1 通知在第一次重启时已领到
本地处理租约，等待 300 秒到期后接续，随后才获得其唯一远端 job。v2 有并发容量等待。
六个 job 各提交、完成一次，共 17 次轮询，其中 11 次等待，最终无 OCR 失败。12:55:12
确认最后一次重启后 Wiki 和云盘都已成功核对，13:02:59 再查 `/readyz=200`，两来源无
错误、未隔离，当日已用 6 次，待处理图片为 0。

完整修订、原件摘要、区域和解析预览保存在 Git 忽略目录
`D:/rag/.research_tmp/m5-source-samples/`。本轮运行标识为 `506c84e1e00c42eca52d930b0019c8dd`，
对应 `m5-ocr-upload-*`、`m5-ocr-review-*`、`m5-ocr-publication-*`、
`m5-ocr-layout-and-submit-*`、`m5-ocr-restart-*` 和 `m5-ocr-worker-trace-*`。
飞书重启后探针为 `m5-closeout-worker-20261127T125512Z.json`。
原始样本和凭据继续留在本机，真实手机拍摄件仍待补测。

#### M5 AI Studio OCR 员工验收与撤权恢复（2026-11-27）

员工调查固定到各自发布版本及图片来源。v1 通知和 v2 三张图均完成回答并引用对应原图。
v1 截图初次 `insufficient_evidence`，截图和表格复验均已取得对应来源，回答生成返回
`generation_failed`。v1 表格首轮也返回 `generation_failed`。两张图均可经已保存来源打开原图。

| 样本 | v1 员工调查 | v2 员工调查 |
| --- | --- | --- |
| 截图 | `8dcafc9fa00f436a807a53c5cdcc0c71` | `51df63e0e41a456bb5b729b2dc7bd677` |
| 拍摄风格通知 | `2a65723dfd4d4c17a50bf1c7073aa89f` | `df46dca8819249adaf3b936055857ec7` |
| 表格 | `e28a29daa7314fddba1dad8634def7a3` | `41affaf0856b40a887da8c8c3140a553` |

代次 29 激活后，员工通过六条保存调查的首条来源打开当前或历史版本。存档、引用详情、原文页、
下载和内联原图均返回 `200`，两种下载逐份匹配上传 SHA-256，匿名同路径均为 `401`。
按用户授权，13:13:39.222 UTC 临时撤销验收员工在 `m5-pilot` 的成员权限，六条调查的上述
五个请求均变为 `403`。13:13:43.495 UTC 恢复成员权限，逐份复查均恢复 `200` 且摘要匹配，
审计 `library.revoke` 和 `library.grant` 均成功。13:13:51 UTC 复查 `/readyz=200`，飞书
Wiki、云盘无错误且未隔离，代次 29。

从知识接入 worktree 执行只读复验。员工复验读取本轮已保存调查和历史原图。

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
& ./.venv/Scripts/python.exe "$samples/verify-m5-ocr-preflight.py"
& ./.venv/Scripts/python.exe "$samples/verify-m5-ocr-employee.py" reads
$run = '506c84e1e00c42eca52d930b0019c8dd'
Get-Content -LiteralPath "$samples/m5-ocr-membership-$run.json" -Raw -Encoding utf8 |
    ConvertFrom-Json | Select-Object revoked_utc, restored_utc, membership_present, passed
```

员工证据保存在同一忽略目录的 `m5-ocr-employee-*`、`m5-ocr-membership-*`、
`m5-ocr-historical-reads-*` 和最终飞书基线 `m5-closeout-worker-20261127T131351Z.json`。
待补真实手机照片，以及 v1 截图和表格的完整回答生成。

#### M5 AI Studio OCR v1 截图与表格问答补验（2026-11-27）

13:22:12–13:25:53 UTC，在临时 PostgreSQL schema 和 v1 Milvus 集合副本中复验。复制前后
核对四份索引文件摘要，使用发布快照 `e7a4049cf92d67667b34d0c6a71aef7ef0303ea123e9207220836d3d9e9495b5`。
经同一试点员工身份登录，沿用 `grok-4.7` 和服务的固定来源调查。将问法收窄为预算上限
及币种，隔离配置允许一次生成重试。

| 样本 | 隔离调查 | 结果 |
| --- | --- | --- |
| v1 截图 | `3b639ebfff4442b9931882a7a303aa52` | 13:24:00.809 UTC `completed / answered` |
| v1 表格 | `5a3a1f71a83a4bcfaf19a73493be3963` | 13:25:52.866 UTC `completed / answered` |

两条回答的金额和币种准确，均引用对应原图。存档、引用、原文页、下载和内联原图均为
`200`，两种下载均匹配各自上传 SHA-256，匿名均为 `401`。临时 schema 和索引副本
已清理。正式试点仍为代次 29，UTC 当日 OCR 用量仍为 6。13:26:31 UTC 复查
`/readyz=200`，飞书 Wiki 与云盘均健康。真实手机拍摄件仍待补测。

复验会在隔离环境发起两条真实调查。原始证据为本机 Git 忽略目录的
`m5-ocr-v1-retest-16eee7690f7547bd.json`。从知识接入 worktree 运行：

```powershell
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/retest-m5-ocr-v1.py'
```

#### M5 AI Studio OCR 纸质件实拍补测（2026-11-27）

用户指定此照片作为纸质件实拍样本并授权外发。按提供的 JPEG 原样上传至 `m5-pilot`
的独立目录来源，批次 `310715259baf21b531163379f9edd230`。13:34 UTC 核对 1706 × 1280
原件，管理端下载和本机归档 SHA-256 均为
`310715259baf21b531163379f9edd23005585dd7d1ef474e4f73091c77d079c0`，匿名访问管理端原件
返回 `401`。UTC 日预算原为 6，已用 6，批次进入 `queued / paddle_daily_budget`，
此时没有远端 job ID。

13:41:43.514 UTC 按用户批准的预算 10 启动 worker，沿用 `m5-pilot` 和飞书配置。
13:42:28.407 首次读到远端 job `119794958132518912`，模型 `PaddleOCR-VL-1.6`。
13:42:48.642 观测到 `ready` 和修订
`d4a9a6e33e62dd2f790db3c034f78c4e0032442e4ce2f192994d02b6d5969617`，待审页返回 `200`。
用量从 6 增至 7，仅观测到一个远端 job。最终没有任务错误。

标题、识别标记、否定词及两行四列的金额、币种、数量、单位和日期逐项吻合。实际返回
HTML 表格，含一行表头与两行数据，单元格顺序正确。4 个布局矩形均在原图范围内。
本轮纸质件核对到待审阶段，试点仍为代次 29。该批次尚未发布，员工引用验收沿用此前
对两版六张图的结果。

13:46:27.506 UTC 完成重启后探针，`/readyz=200`，Wiki 与云盘均完成新一轮成功检查，
无错误且未隔离。发布代次为 29，证据为 `m5-closeout-worker-20261127T134627Z.json`。

从知识接入 worktree 执行以下命令读取状态，并在 OCR 完成后复核。命令只读试点，
本机证据追加到 Git 忽略目录的 `m5-ocr-phone-310715259baf21b531163379f9edd230.json`。

```powershell
& ./.venv/Scripts/python.exe 'D:/rag/.research_tmp/m5-source-samples/check-m5-ocr-phone.py'
```

#### M5 AI Studio OCR 正式试点验收完成（2026-11-27）

13:54:44.919 UTC，`m5-pilot` 短暂切回 v1（代次 30），为非管理员员工创建两个固定到 v1
快照和单一图片来源的调查。13:54:45.780 UTC 恢复 v2（代次 31），两条调查继续读取各自固定的快照。

| 样本 | 正式员工调查 | 完成时间（UTC） |
| --- | --- | --- |
| v1 截图 | `8f0603a21cbe49f0af99ef297e90c887` | 13:57:19.687 |
| v1 表格 | `e88afe21d23646d180058521f3a0504e` | 13:58:45.137 |
| 纸质件实拍 | `168bdf17583347e3b3b8fced743e2f79` | 16:24:55.571 |

13:59:16.286 UTC 发布纸质件，代次 32，版本 `import-4c37a4cdcb87455034ce69a13f3eff1e`。
发布前后的清单核对保留了原有 14 份文档，仅新增该 JPEG。沿用 OCR job `119794958132518912`，
发布和问答复验前后的 UTC 当日 OCR 提交计数均为 7，获准日预算为 10。

纸质件前三次调查均返回 `generation_failed`。首条已完成检索和原文读取，后两条在首个模型
调用阶段失败。16:23:28.595 UTC 用表格标记 `梅湾灯塔-W02` 发起同来源调查，沿用正式模型
`grok-4.7`。一次检索、一次原文读取后完成回答，金额和币种与表格一致。三条补验调查
均为 `completed / answered` 且引用各自原图。员工访问存档、引用详情、原文页、下载和内联
原图均为 `200`，两种原图逐份匹配上传 SHA-256，同路径匿名请求均为 `401`。

16:25:02 UTC 在代次 32 再次检查两版六张合成图的历史原图，员工访问和原图摘要全部通过，
匿名全部为 `401`。16:25:29 UTC `/readyz=200`，飞书 Wiki 和云盘无错误且未隔离。

正式调查证据为 `m5-ocr-formal-gaps.json`，飞书健康证据为 `m5-closeout-worker-20261127T162529Z.json`。
从知识接入 worktree 运行以下命令复验已有调查和服务状态，证据写入 Git 忽略目录。

```powershell
$samples = 'D:/rag/.research_tmp/m5-source-samples'
& ./.venv/Scripts/python.exe "$samples/verify-m5-ocr-formal-gaps.py" reads
& ./.venv/Scripts/python.exe "$samples/verify-m5-ocr-employee.py" reads
& ./.venv/Scripts/python.exe "$samples/verify-m5-worker.py"
```
