# 知识库受控发布、更新和回滚

工作台的[资料管理](web-library-import.md)支持查看当前版本、阅读已发布文件正文、导入 Markdown 和纯文本、移除资料及回滚，发布和回滚沿用同一套事务。回滚前可逐文件对照当前版本与上一生效版本的正文，目录原件可用时也可打开对应修订。

## 登记现有索引

在指定 worktree 的仓库根执行。先停用以 `--libraries` 启动的旧共享服务及索引写入进程，然后备份 PostgreSQL 和已发布的 Milvus 数据。以下命令沿用共享服务的 `ZHRAG_DATABASE_URL` 和已启用的管理员账号。登记时使用当前服务对应的两份原始产物，以便旧调查能沿原快照继续。

```powershell
$python = '.venv/Scripts/python.exe'
& $python scripts/manage_identity.py migrate
& $python scripts/manage_libraries.py --admin admin register all-staff v1 --artifacts indexes/tidb --uri indexes/tidb/milvus.db --alias tidb_chunks --request-id initial-all-staff
& $python scripts/manage_libraries.py --admin admin register team-handbook v1 --artifacts indexes/handbook --uri indexes/handbook/milvus.db --alias handbook_chunks --request-id initial-handbook
& $python scripts/serve.py --managed-libraries all-staff team-handbook --enable-agent --enable-generation
```

`--admin` 交互读取密码。自动化可从已有管理员会话取得令牌，并通过环境变量 `ZHRAG_ADMIN_SESSION_TOKEN` 传入。每次切换在事务内检查会话有效且账号仍启用并拥有管理员角色。`--managed-libraries` 是服务暴露的库 ID 列表，每个库须先登记。沿用原先的 HTTPS 反向代理和 `--origin` 配置。

迁移 `002` 增加版本注册表、当前和上一个生效版本、切换命令表、调查版本外键。已存在的调查保留原数据，由原始索引快照匹配已登记版本。找不到匹配快照的调查继续遵循 `snapshot_or_model_mismatch`，已有引用仍由原检查点和当前授权控制。

## 准备和切换

使用已有构建产物中的 `state.json` 和 `sparse_index.json`。需要用 TiDB 构建器生成新产物时，选择 `scripts/build_index.py --stage --embed` 并提供新产物目录、Milvus URI 和 `--version`。构建器使用新的物理集合名称，写入后沿用行数和取回校验。`--embed` 可能使用付费服务。已构建索引的下列 CLI 命令使用 PostgreSQL 及 Milvus。

```powershell
& $python scripts/manage_libraries.py --admin admin prepare team-handbook v2 --artifacts indexes/releases/handbook-v2 --uri indexes/releases/handbook-v2/milvus.db
& $python scripts/manage_libraries.py --admin admin status team-handbook
& $python scripts/manage_libraries.py --admin admin activate team-handbook v2 --expect v1 --generation 1 --request-id handbook-publish-v2
& $python scripts/manage_libraries.py --admin admin rollback team-handbook --expect v2 --generation 2 --request-id handbook-rollback-v2
```

`register` 和 `prepare` 检查文档 manifest、索引维度与既有 Qwen3-8B 文档嵌入 profile。逐批从 Milvus 取回所有段落，核对行数、段落 ID、来源、文档哈希、顺序和实际稀疏向量，并从段落重建 BM25 词表和语料指纹。对 v1 历史产物，嵌入模型身份沿用构建方记录的 profile。服务装配另检查配置的实际查询模型。PostgreSQL 保留清单和词表完整副本，服务按该版本的 URI 和物理集合名装载。发布后的 Milvus 集合须保持不可变，并和 PostgreSQL 一起备份。使用 Milvus Lite 时，服务运行期间应在另一个 Lite 数据目录构建和准备新版，避免文件级进程独占锁。

`status` 返回 `version`、`previous_version` 和 `generation`。激活和回滚同时比较当前版本及其递增代次，错误 `stale_library_release` 表明原意图的前置状态已改变。相同管理员重试完全相同的命令和请求 ID 会返回原收据，即使后续又有发布。相同请求 ID 与不同意图返回 `idempotency_conflict`。要确认当前生效版本，重新执行 `status`。成功的激活和回滚会将版本指针、收据、审计一起提交，回滚目标是切换前最近一次生效的版本。

网页回滚预览在读取文件清单前后核验这三个字段，正文按明确指定的版本和文件身份读取。文件变化中的新增表示回滚恢复，移除表示回滚删除；文件只在一侧存在时明确显示另一侧缺失。读取预览、正文和原件都不会切换版本或调用嵌入服务，确认时仍由原切换事务检查权限、版本、代次及请求标识。详细操作见[文件正文与回滚对照](web-library-import.md#文件正文与回滚对照)。

新调查在创建事务内确认并钉住当前版本。正在运行、暂停或等待补充的调查继续使用原版本。重新取引用、恢复、事件回放和订阅仍使用当下的库授权。出现结果未知的尝试时保留现有停止恢复逻辑。CLI 保留全部准备完成的版本和集合引用，供历史调查及回滚使用。

## 复验

要验证 PostgreSQL 与 Milvus 一起迁往新环境，按[内网试点与整套恢复](managed-pilot-deployment.md)配置独立的向量实例和存储账号。

按[共享试点](identity-access-audit-p0.md#共享试点联合验收)准备 PostgreSQL、Milvus Lite、OpenSSL 和 Chromium。设置 `ZHRAG_TEST_DATABASE_URL`，可用 `ZHRAG_PILOT_RESTORE_DATABASE_URL` 指定独立恢复实例，再执行：

```powershell
& $python -m pytest
& $python -m ruff check src tests scripts
& $python -m ruff format --check src tests scripts
& $python -m mypy
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run format:check
npm.cmd --prefix frontend run test:e2e
npm.cmd --prefix frontend run test:persistence
npm.cmd --prefix frontend run test:pilot
```

联合验收使用真实 PostgreSQL、三套物理集合、回环 HTTPS Chromium、原创合成资料和离线供应商替身。它验证并发激活、重试、代次防护、已更新指针但尚未落审计时强杀真实 CLI、重启加载、引用内容、跨版本续跑、撤权后回滚及备份恢复。输入捕获逐阶段断言 A 只发送全员库内容，B 的重排和模型输入随生效版本改变。现有联合验收继续覆盖结果未知的模型调用和活动 SSE 撤权。TiDB、CRUD-RAG、79 条 Agent 任务的配置及统计口径沿用原入口。

### 2026-11-24 本机联合验收

两项用例通过。源库和独立恢复实例均为 PostgreSQL 17.12。并发激活两个命令只提交一个切换。
强杀待提交的回滚命令后，重新启动的服务仍加载 v2，数据库中没有该次切换的收据和审计。
随后用原命令重试，切换到 v1。恢复实例逐表比对了版本、收据、授权、调查和审计，B 的三项
受限访问仍返回 403，未触发供应商调用。

| 生效版本 | A 的重排请求 | A 的模型请求 | A 输入中的受限条款 | B 的新答案和引用 |
| --- | ---: | ---: | ---: | --- |
| v1 | 1 | 3 | 0 | v1 |
| v2 | 1 | 3 | 0 | v2 |
| 回滚到 v1 | 1 | 3 | 0 | v1 |

切换到 v2 后，登记前创建的 v1 调查保留证据并继续完成。回滚到 v1 后，回滚前创建的 v2
调查仍可在授权有效时打开 v2 引用。结果未知的原模型调用在恢复后没有重发。
