# 内网试点与整套备份恢复

## 启动环境

将 PostgreSQL 与 Milvus 放在受控网络，应用通过 HTTPS 反向代理提供工作台和 API。同一 HTTPS 来源承载会话 Cookie 和 SSE。[反向代理配置示例](../deploy/pilot/nginx-location.conf)关闭了响应缓冲。应用端口保持在回环上，`--origin` 填与用户浏览器一致的 HTTPS 地址。

使用专用 PostgreSQL 数据库。运行应用所需迁移并按[受控发布指南](controlled-library-releases.md)登记账号和知识库。内网试点可用[固定版本 Compose 配置](../deploy/pilot/compose.yaml)启动启用了认证的 Milvus Standalone。默认端口只绑定回环。

```powershell
docker compose -f deploy/pilot/compose.yaml -p zhrag-pilot up -d --wait
```

在备用环境以另一个项目名运行。共用一台主机演练时，`ZHRAG_PILOT_MILVUS_PORT` 和 `ZHRAG_PILOT_MILVUS_HEALTH_PORT` 为第二个项目选择不同端口。源和备用环境各用独立的 Milvus 数据卷和 PostgreSQL 实例。

## 存储连接和账号

设置 `ZHRAG_MILVUS_ADMIN_TOKEN`、`ZHRAG_MILVUS_READER_TOKEN`、`ZHRAG_MILVUS_WRITER_TOKEN`，值为对应的 `用户名:密码`。在新实例上用管理员凭据执行：

```powershell
$python = '.venv/Scripts/python.exe'
& $python scripts/configure_milvus_roles.py --uri http://127.0.0.1:19530
```

新实例使用默认 root 密码时，可同时设置 `ZHRAG_MILVUS_NEW_ADMIN_PASSWORD` 以在配置成功后更新密码。工作台进程只使用读取凭据，索引构建、登记和恢复环境使用写入凭据。备份只需要读取 Milvus 的权限。账号密码、令牌与 PostgreSQL 连接凭据放到部署的密钥配置。

设置 `ZHRAG_MILVUS_CONNECTIONS` 指向每个环境自己的 JSON。文件只保存引用的环境变量名：

```json
{
  "milvus://pilot": {
    "uri": "http://127.0.0.1:19530",
    "database": "default",
    "token_env": "ZHRAG_MILVUS_READER_TOKEN"
  }
}
```

索引构建和管理员登记可用 `--uri milvus://pilot`。备用环境将同一逻辑名称指向自己的端口和数据库。已有版本以绝对文件路径或 HTTP(S) URI 登记的，也可以用原登记值作 JSON 的键。恢复时 PostgreSQL 中的版本、快照、授权和审计原样还原。普通服务启动方式为：

```powershell
& $python scripts/serve.py --managed-libraries all-staff team-handbook --enable-agent --enable-generation --origin https://rag.pilot.example
```

`/readyz` 检查 PostgreSQL 和受控库当前 Milvus 集合，依赖不可用时返回 `503`。Milvus 实例、文档版本或发布发生故障时，按发布 CLI 的 `status` 和审计排查。服务将发布时已认证的物理集合视为不可变。

## 知识接入部署

为试点单独配置 PostgreSQL、Milvus 数据库或实例和持久化原件目录。在仓库根安装 service、milvus
和 ingestion 所需依赖，构建前端，应用迁移 001–015。创建受限目标库并显式授予试点员工和资料管理员
成员权限。权限与接入范围核对见[资料负责人操作说明](knowledge-ingestion-pilot-operations.md)。

```powershell
uv sync --locked --extra dev --extra service --extra milvus --extra ingestion --python 3.13
npm.cmd --prefix frontend run build
& $python scripts/manage_identity.py migrate
& $python scripts/serve.py --managed-libraries team-handbook --web-import-uri milvus://pilot --web-import-writer-connections C:/rag-pilot/milvus-writer.json --directory-originals C:/rag-pilot/originals --enable-agent --enable-generation --origin https://rag.pilot.example
```

`ZHRAG_MILVUS_CONNECTIONS` 的读配置和 `--web-import-writer-connections` 的写配置须将
同一定位符指向同一实例和 Milvus 数据库。Web 进程仅在准备发布时使用写配置。
原件目录只挂载给服务、worker 和备份进程，HTTPS 代理的单请求大小限制应覆盖 16 MiB 文件上传。
先确认 `/readyz` 返回 200，再启动独立 worker。它与 Web 使用同一 PostgreSQL 和原件目录。

```powershell
& $python scripts/directory_ingestion_worker.py --originals C:/rag-pilot/originals
```

网页「新建知识库」在启用 `--managed-libraries` 与 `--web-import-uri` 后可用。新库复用当前导入存储并保存独立版本，自动授予创建者成员权限，无需重启。目录范围由初始挂载库、导入定位符及实际存储地址和数据库确定；升级时保持这些配置，重启后恢复本部署创建的库。更换挂载库集合或导入存储前需核对并迁移创建目录，不自动加载同数据库中其他部署或未挂载的 CLI 库。

- 按[目录导入](web-library-import.md#目录导入)预置 Docling 和中文 OCR 模型。图片云端 OCR 默认
  允许所有现有及未来新建知识库，配置 `PADDLEOCR_ACCESS_TOKEN` 和正数 `--paddle-daily-budget`。
  需要限制范围时显式指定 `--paddle-library`，可重复指定多个库。
- GitHub App 私钥文件及应用 ID 通过 worker 环境的 `ZHRAG_GITHUB_PRIVATE_KEY_FILE` 和
  `ZHRAG_GITHUB_APP_ID` 提供，未绑定应用的旧来源继续使用这套配置。
  管理员也可在网页按知识库上传并验证应用私钥，数据库只保存密文。
  解密密钥默认保存在原件目录同级的 `<原件目录名>-github-credentials/encryption.key`，
  可通过 `ZHRAG_GITHUB_CREDENTIALS_DIR` 指定位置；Web 和 worker 必须共享同一凭据目录。
  首次保存自动创建受限目录，POSIX 使用 0700/0600，Windows 仅授予运行账号和 SYSTEM。
  部署升级保留该目录，并与数据库分别备份。已有密文的解密密钥缺失时，恢复原密钥再使用；系统不会创建替代密钥。
  飞书应用可在网页直接填写并验证 App ID / App Secret，按库保存密文并绑定来源。
  解密密钥默认位于 `<原件目录名>-feishu-credentials/encryption.key`，
  可用 `ZHRAG_FEISHU_CREDENTIALS_DIR` 指定共享目录；Web 和 worker 使用相同路径，升级保留并独立备份。
  文件权限和密钥丢失处理与 GitHub 相同。轮换后下一轮采集加载新凭证，不会自动解除来源隔离。
  未绑定网页应用的旧来源继续使用 `ZHRAG_FEISHU_APP_ID` 和 `ZHRAG_FEISHU_APP_SECRET`。
  只授权需接入的仓库、Wiki 或云盘范围。
  两个连接器默认每五分钟核对，也可在工作台手动触发。
- 上线前复核当前服务配置的嵌入、重排和回答端点。原件、备份、私钥与连接凭据各自保管。
  真实接入前先按[试点操作说明](knowledge-ingestion-pilot-operations.md)确认授权和外发范围，按来源记录核对结果。

## 整套备份与恢复

使用能读取源应用数据库的 PostgreSQL 凭据和 Milvus 读取配置。暂停 Web 写入、执行器、接入
worker 以及原件清理，保留所有已登记版本的物理集合。CLI 使用同一 PostgreSQL 快照导出
`pg_dump`、版本注册表和受管原件清单，清单包括历史、待审、解析失败及飞书未完成核对已取得的原件。
每个已登记版本的正文、稠密向量和稀疏向量逐段导出。全部数据与 SHA-256 完成后才写
`backup.json`。备份包含账号数据、历史及待审资料，使用权限受控的存储。凭据配置单独保管。

```powershell
# 源 PostgreSQL DSN 和 Milvus 读取配置
& $python scripts/backup_managed.py create indexes/backup/pilot-001 --originals C:/rag-pilot/originals
# 改用空的目标 PostgreSQL 数据库及 Milvus 写入配置
& $python scripts/backup_managed.py restore indexes/backup/pilot-001 --originals C:/rag-recovery/originals
```

`pg_dump`、`pg_restore` 需在 PATH 内，Windows 可通过 `ZHRAG_PG_BIN` 指定其目录。
恢复映射须显式列出每个 Milvus 定位符。使用空 PostgreSQL 数据库、新 Milvus 集合和空原件目录。
先校验备份文件摘要，再复制原件、重建向量集合并逐段读回，最后恢复 PostgreSQL 并比较版本及原件清单。
中途退出时保留备份，改用新的空目标重试。没有受管原件的部署可省略 `--originals`。若沿用
旧版 v1 包，先从同期单独备份恢复原件目录，并用 `--originals` 指向该目录。CLI 在导入 PostgreSQL
后按数据库中的原件清单校验这些文件。手头只有 v1 包时，应从仍保留原件的源环境重做 v2 包。

恢复后为 Web 和 worker 配置备用库和新原件目录。对外切换前先比对备份时点至当前的成员撤权、
来源隔离和停用操作，并在恢复端补齐。保留备份中的隔离状态，逐个核对恢复权限。检查
`/readyz`、版本、待审清单、审计、员工检索、允许的历史引用与拒绝访问，以及发布和回滚，
再切换入口并恢复计划任务。

## 联合验收

按[共享试点测试环境](identity-access-audit-p0.md#共享试点联合验收)准备浏览器、PostgreSQL 客户端和两个测试实例。将 `ZHRAG_TEST_DATABASE_URL` 和 `ZHRAG_PILOT_RESTORE_DATABASE_URL` 分别指向源、恢复 PostgreSQL。准备四份 Milvus 连接 JSON，都以 `milvus://pilot` 为键。向测试进程提供对应令牌，设置以下文件路径：

| 环境变量 | 连接用途 |
| --- | --- |
| `ZHRAG_PILOT_MILVUS_SOURCE_READER` | 源工作台和逻辑备份 |
| `ZHRAG_PILOT_MILVUS_SOURCE_WRITER` | 构建并登记合成资料 |
| `ZHRAG_PILOT_MILVUS_TARGET_WRITER` | 导入合成集合 |
| `ZHRAG_PILOT_MILVUS_TARGET_READER` | 恢复后的工作台 |

```powershell
npm.cmd --prefix frontend run test:pilot
```

测试在源和目标使用独立 PostgreSQL 数据库。为本次运行的 Milvus 物理集合生成独立名称，使用专用可丢弃的向量实例。用例验证读取账号被数据库拒绝写入、三套 Milvus 集合逐行恢复、旧引用和新检索、恢复实例上的再次激活和回滚及撤权。省略四个 Milvus 文件变量时，受控发布用例用独立的 Milvus Lite 文件演练同一个备份和恢复流程。

### 2026-11-24 本机隔离演练

两项联合用例通过。源和恢复端分别运行 PostgreSQL 17.12 和 Milvus Standalone 2.6.7，使用独立数据目录或数据卷。浏览器通过回环 HTTPS 反向代理访问应用。备份完成后停止源 Milvus，应用仍能从恢复端读取三个物理集合，并在那里执行再次激活和回滚。

Milvus 拒绝了读取账号的写入尝试。A 在 v1、v2、首次回滚和恢复后的四个阶段共发出 4 次重排与 12 次模型请求，受限内容出现 0 次。B 的旧引用和新回答与各自版本一致。恢复端撤权并回滚后，创建、引用、恢复请求均返回 403，供应商调用增量为 0。验收使用原创合成资料和离线供应商替身。
