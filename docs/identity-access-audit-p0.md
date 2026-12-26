# 身份、权限与审计 P0

共享模式使用 PostgreSQL 保存本地账号、会话、知识库、成员授权、审计和持久调查。管理员通过受保护的 HTTP API 管理授权。普通用户只看自己创建且当前仍可访问的调查。全员库对每个有效登录账号开放，受限库要求显式授权。管理员角色也遵守这两条内容访问规则。

启用受管网页导入的服务支持管理员 `POST /api/admin/imports` 创建知识库，提交 `name`（1–100 个字符）和 `request_id`（32 位小写十六进制）。创建事务同时保存受限库、授予创建者成员权限并记录 `library.create` 审计。同一管理员在同一部署重试相同标识和名称会复用结果，改换名称返回 `library_creation_conflict`。网页新库默认仅创建者可查询和管理资料，管理员可在创建后调整访问范围。

每个知识库配置独立的 Milvus 物理集合和稀疏索引目录。后端校验请求的 `library_id` 后再选择检索器。dense、sparse、段落读取和重排使用该库的检索器，模型只接收该请求按授权取得的证据。旧 `/api/investigate` 和 `/api/investigate/stream` 保留请求级语义，也要求登录和选库。共享模式的根页面打开已构建的工作台。

共享模式按各库已发布的段落数量计算重排深度，单段落知识库也可完成搜索。固定的 TiDB 和 CRUD-RAG 评测深度继续适用于原有评测入口。

## 启动共享服务

现有共享库可按[知识库受控发布](controlled-library-releases.md)登记进 PostgreSQL，
再用 `--managed-libraries` 启用版本切换。以下步骤提供旧索引的初始装配方式。

准备专用 PostgreSQL 数据库、已发布的知识库索引和供应商配置。在仓库根执行：

```powershell
uv sync --extra service --extra milvus --extra dev --python 3.13
npm --prefix frontend ci
npm --prefix frontend run build

$env:ZHRAG_DATABASE_URL = 'postgresql://应用用户:密码@127.0.0.1:5432/zhrag'
.venv/Scripts/python.exe scripts/manage_identity.py migrate
.venv/Scripts/python.exe scripts/manage_identity.py user-add admin --admin
.venv/Scripts/python.exe scripts/manage_identity.py user-add alice
.venv/Scripts/python.exe scripts/manage_identity.py user-add bob
.venv/Scripts/python.exe scripts/manage_identity.py library-add all-staff '全员资料库' --all-users
.venv/Scripts/python.exe scripts/manage_identity.py library-add team-handbook '团队手册库'
```

账号命令在终端交互读取密码。将以下结构写到本地 `indexes/service-libraries.json`，按实际发布记录修改目录、地址和别名。相对路径以清单所在目录为基准：

```json
[
  {
    "id": "all-staff",
    "artifacts": "tidb",
    "uri": "tidb/milvus.db",
    "alias": "tidb_chunks"
  },
  {
    "id": "team-handbook",
    "artifacts": "handbook",
    "uri": "handbook/milvus.db",
    "alias": "handbook_chunks"
  }
]
```

```powershell
uv run --extra service --extra milvus --with milvus-lite==3.2.0 python scripts/serve.py --libraries indexes/service-libraries.json --enable-agent --enable-generation
```

在 `http://127.0.0.1:8000/workbench/` 登录和选择知识库。从不同域名提供共享服务时，使用 TLS 反向代理，配置 `--origin https://实际域名`，让工作台与 API 通过同一来源访问。HTTPS 来源启用 Secure Cookie。PG 配置缺失、迁移失败或知识库登记不匹配时，共享服务拒绝启动。`--local` 在回环上提供原来的匿名、请求级评估服务。纯前端模拟用 `npm --prefix frontend run dev` 启动。

## 管理和审计

通过 `POST /api/session/login` 提交 `{"username":"…","password":"…"}`，客户端保存响应的 HttpOnly 会话 Cookie。工作台代办登录、会话刷新和退出。`POST /api/session/logout` 作废该会话，停用账号作废其所有会话。管理员可在[权限管理](web-library-import.md#管理知识库权限)编辑授权，或从 `GET /api/admin/access` 取得账号、本部署挂载的知识库和显式成员列表。每个库的 `all_users` 表示是否对全部有效登录账号开放，`restricted_only` 表示存在要求受限访问的远端来源或应用凭据。

| 方法与路径 | 作用 |
| --- | --- |
| `PUT /api/admin/libraries/{library_id}/access` | 一起保存全员标记与显式成员名单 |
| `PUT /api/admin/libraries/{library_id}/members/{user_id}` | 授予访问 |
| `DELETE /api/admin/libraries/{library_id}/members/{user_id}` | 撤销显式授权 |
| `POST /api/admin/users/{user_id}/disable` | 停用账号 |
| `GET /api/admin/audit?user_id=…` | 查该用户作为操作人或对象的审计 |
| `GET /api/admin/audit?resource_type=library&resource_id=…` | 按资源查授权记录 |
| `GET /api/admin/audit?library_id=…` | 查与该库关联的调查和授权操作 |

保存时提交 `all_users`（布尔值）、`member_ids`（完整账号 ID 数组）和 `expected`（编辑前的这两个字段）。例如将一个没有显式成员的全员库收紧到一个账号时，请将下面的示例 ID 换成目标用户 ID。

```json
{
  "all_users": false,
  "member_ids": ["0123456789abcdef0123456789abcdef"],
  "expected": {"all_users": true, "member_ids": []}
}
```

成功返回 204。当前策略已变化、目标账号已停用或来源要求受限时返回 409，请重新读取授权。全员模式下仅撤销显式成员不会阻止该账号查询。范围变更分别记录 `library.open` 或 `library.restrict`，成员增减记录 `library.grant` 或 `library.revoke`。

审计用响应头 `X-Request-ID` 关联请求。返回事件 ID、时间、动作、操作人、对象、资源和结果，可通过 `before` 向前翻页。审计字段排除凭据、问题、正文和模型载荷。授权变更、活动任务的租约废止和相应审计在同一事务内提交。

## 从 SQLite 切换

停止旧服务及执行器并备份原有 SQLite 和关联 WAL 数据。新试点以空 PG 启动，迁移记录在 `schema_migrations`。旧文件保留在原处，共享服务不会打开或同步它们。需要延续历史时，先确认每条记录的用户和知识库映射，保留 run ID、事件顺序和恢复状态，再做单独导入和核验。未映射的调查继续留在归档中。

`runs.created_by` 指向创建人，`runs.owner` 保留执行器租约语义。创建键在用户内唯一。并发写入在 PG 上锁定调查行，服务端时钟用于租约，epoch 拒绝迟到执行器。恢复只继续已保存边界。若调用尝试已登记且结果未知，调查进入 `unrecoverable`，重启不会自动重发。撤权后的 SSE 会关闭，重连、详情、引用和控制操作重新检查当前授权。

## 离线复验

在可丢弃的 PG 上设置测试 DSN。以下命令用独立 schema，合成替身记录检索、重排和模型输入。

```powershell
$env:ZHRAG_TEST_DATABASE_URL = 'postgresql://测试用户:密码@127.0.0.1:5432/zhrag_test'
.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m ruff check src tests scripts
.venv/Scripts/python.exe -m ruff format --check src tests scripts
.venv/Scripts/python.exe -m mypy
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend run format:check
npm --prefix frontend exec playwright install chromium
npm --prefix frontend run test:e2e
npm --prefix frontend run test:persistence
```

交互式试点可运行 `.venv/Scripts/python.exe scripts/serve_identity_demo.py --schema zhrag_demo_identity`，打开 `http://127.0.0.1:8015/workbench/`。合成账号为 `pilot-a`、`pilot-b` 和 `pilot-admin`，一次性测试密码为 `synthetic-pilot-password`。两位用户询问“星桥的备份制度是什么？”，B 选择团队手册库后可以查看独有条款和引用。A 只看得到全员库。管理员撤销 B 的手册访问后，用相同 schema 重启复查。初始授权只在新 schema 创建时写入。

自动化验收见 `tests/test_identity_p0.py` 和 `frontend/integration/identity.spec.ts`。已有恢复用例在 PostgreSQL 上验证并发抢占、控制命令幂等、流游标、子进程硬退出及结果未知时停止恢复。验收使用原创合成材料和离线模型替身。

## 共享试点联合验收

`test:pilot` 从空 PostgreSQL 数据库迁移并创建试点账号，然后用 `scripts/serve.py` 装载同一 Milvus Lite 实例中的两套物理集合和各自的稀疏索引。Chromium 通过回环 HTTPS 反向代理访问工作台和 API，确认登录 Cookie 带 `Secure`、`HttpOnly` 和 `SameSite=Strict`。试点配置在 Chromium 中接受当次生成的自签证书。正式试点入口应使用受客户端信任的证书。

准备能创建数据库的测试账号。将 PostgreSQL 的 `pg_dump`、`pg_restore` 和 OpenSSL 加入 `PATH`。Windows 上可以用 `ZHRAG_PILOT_PG_BIN` 指定客户端工具目录，用 `ZHRAG_PILOT_OPENSSL` 指定 OpenSSL 可执行文件。以下命令在仓库根执行。

```powershell
uv sync --locked --extra dev --extra service --extra milvus --python 3.13
uv pip install milvus-lite==3.2.0
npm --prefix frontend ci
npm --prefix frontend run build
npm --prefix frontend exec -- playwright install chromium

$env:ZHRAG_TEST_DATABASE_URL = 'postgresql://测试用户:密码@127.0.0.1:5432/postgres'
npm --prefix frontend run test:pilot
```

可以设置 `ZHRAG_PILOT_RESTORE_DATABASE_URL` 指向另一个测试 PostgreSQL 实例，用独立账号演练恢复。默认在源实例创建独立的恢复数据库。

试点只给服务提供指向回环替身的供应商配置。断言要求两位用户提交同一问题后，A 的重排文档与模型请求中受限条款出现次数为零，B 的两类请求都包含该条款并可打开引用。撤权时保持 SSE 连接，核对流结束与受限正文零交付。重启后复查搜索、调查详情、引用、事件回放、SSE 重连、恢复接口和撤权审计。

恢复演练在一次模型调用已送达且尚未返回时终止服务。测试用 `pg_dump` 生成备份，向第二个空数据库执行 `pg_restore`，逐表核对迁移、身份、授权、会话、审计和调查数据。分别从源库和恢复库启动，确认受限内容仍不可访问，结果未知的调查禁止恢复且替身只收到原来的一次调用。测试结束后删除两个独立数据库。备份和索引使用合成数据，验收文件位于 `frontend/test-results/pilot/`。
