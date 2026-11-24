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

## 整套备份与恢复

使用能读取源应用数据库的 PostgreSQL 凭据和 Milvus 读取配置。确保版本登记对应的 Milvus 集合保持不变，运营切换时停写入和执行器。CLI 用同一个 PostgreSQL 快照读取版本清单并运行 `pg_dump`，导出每个已登记版本的原始正文、稠密向量和稀疏向量。`backup.json` 完成后标记整包可用。备份包含账号数据和资料，需要受控存储。

```powershell
# 源 PostgreSQL DSN 和 Milvus 读取配置
& $python scripts/backup_managed.py create indexes/backup/pilot-001
# 改用空的目标 PostgreSQL 数据库及 Milvus 写入配置
& $python scripts/backup_managed.py restore indexes/backup/pilot-001
```

`pg_dump`、`pg_restore` 需在 PATH 内，Windows 可通过 `ZHRAG_PG_BIN` 指定其目录。恢复配置须显式映射备份中的每个 Milvus 定位符。恢复检查文件摘要、目标库和物理集合是否为空。在目标集合重建索引、逐段读回检查后才导入 PostgreSQL。中途退出可以改用新的空目标重新执行。保留源环境，直至备用环境的就绪检查、资料检索、旧引用、权限、发布和回滚验收通过，再切换入口。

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
