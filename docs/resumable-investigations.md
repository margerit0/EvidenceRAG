# 可暂停、可恢复的文档调查

本版围绕同一调查保存执行状态；不是通用聊天记忆或工作流编辑器。继续复用原有受限动作、
证据读取、引用校验、可选规划和答案复核。所有默认验证使用原创合成内容，不访问付费 API。

## 四项能力分别验收

2026-10-28 独立审查的两个 P1、四个 P2 已复现并修复。基线为 `63147d6`；本轮 Python 1,829、
前端单测 37、浏览器 53、真实后端集成 1 项及另行执行的 13 个真实子进程崩溃窗口通过。
下表四项在本文限定的本地离线工程合同内分别验收，完整证据、基线失败与未验证范围见
[当次验收记录](archive/frontend-next-session.md)。不以首次实现方的旧集成通过替代本轮结果。

| 能力 | 执行语义 | 验证入口 |
| --- | --- | --- |
| 进度重新订阅 | GET 订阅不启动执行；断线不取消；按单调事件序号补收并去重 | 前端 API 单测、真实后端浏览器断网/刷新回归 |
| 等待补充后继续 | `waiting_input` 保存问题和证据；补充绑定 `wait_id`，保留编号及累计预算 | `tests/test_investigations.py`，真实后端浏览器回归 |
| 主动暂停后继续 | `pausing` 等当前调用返回且结果落盘；`paused` 才表示已停止推进 | 模型/检索/复核中暂停测试，页面内及真实后端浏览器回归 |
| 服务进程重启 | 从保存的阶段恢复；已保存结果不重发；结果未知时停止恢复 | 强制退出子进程测试、重建 FastAPI/执行器测试、真实后端停止/重启回归 |

## 启动与完整演示

使用实际索引时，按[共享服务部署指南](identity-access-audit-p0.md)配置 PostgreSQL、账号和知识库。
以 `--enable-agent` 启动后打开服务的 `/workbench/`，登录后选择知识库。创建调查后获得稳定的
`run_id`。历史会加载该用户当前有权限的调查，选择后可查看执行图、时间线、已读证据和答案引用。

无需语料和密钥的完整演示：

```powershell
uv sync --extra dev --extra service --python 3.13
npm --prefix frontend ci
npm --prefix frontend run build
$env:ZHRAG_TEST_DATABASE_URL = 'postgresql://测试用户:密码@127.0.0.1:5432/zhrag_test'
.venv/Scripts/python.exe scripts/serve_investigation_demo.py
```

1. 打开 `http://127.0.0.1:8011/workbench/`，用 `demo` 和合成密码 `synthetic-demo-password` 登录。模型显示 `synthetic-demo`。
2. 发起“星桥集群是否可以升级？”。后端读取原创合成证据，再询问当前版本和目标版本。
3. 刷新页面：应回到同一调查，历史和证据仍在。也可从“运行历史”重新选择。
4. 在原调查填写“甲版升级到乙版”，点击“提交补充并继续”，随即点击“暂停调查”。
   若当前调用尚未返回，会先显示“正在暂停”；等待变成“已暂停”。
5. 在运行演示后端的终端按 Ctrl+C，使用**同一命令、数据库及 delay 配置**重启。
6. 刷新页面，确认同一调查仍是已暂停，点击“继续调查”。它沿用已读证据和预算完成答案。
7. 点击答案引用，核对“版本准备”和“回退演练”的完整合成原文；展开已提交补充信息核对输入。

演示后端默认每次假模型调用延迟两秒，便于操作；不代表模型速度或质量。`--delay` 可调整，
但它也进入合成模型配置指纹，恢复时应保持不变。默认使用测试数据库中的 `zhrag_demo_recovery` schema。
原纯前端演示继续可用，新增“暂停与恢复”场景展示原地补充、暂停和继续；该场景只在页面内存，
不会冒充跨进程持久恢复。模拟模式中显示的真实历史为只读，暂停、恢复、取消与补充入口禁用；
真实控制命令等待响应期间禁止切换模式。重新切回连接服务会重新订阅，并恢复操作入口。
历史列表是最近一百条的摘要，不是删除清单；迟到的响应保留本地新建任务和更近的完整快照。

合成后端还提供两条固定演示路径。输入“你能做什么”，再补充“直接帮我搜索口令相关内容”。
也可新建调查输入“帮我搜索口令相关内容”，刷新后按原顺序看到登录口令与动态口令，回复“所有”。
两条脚本都读取两个候选并给出引用，演示只验证交互与恢复。其他输入不用于检验这两条脚本的语义。

## 状态机与所有权

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: 执行器取得租约
    running --> waiting_input: 必要信息缺失
    waiting_input --> resuming: 补充匹配 wait_id
    running --> pausing: 用户暂停
    pausing --> paused: 调用返回并保存边界
    paused --> resuming: 用户继续
    resuming --> running: 校验快照并取得新代次
    running --> interrupted: 租约失效且边界可靠
    interrupted --> resuming: 用户确认继续
    running --> unrecoverable: 调用结果未知
    running --> completed: 答案或证据不足
    running --> failed: 已知模型/工具/校验故障
    running --> budget_exhausted: 累计预算耗尽
    running --> cancelling: 用户取消
    cancelling --> cancelled: 当前调用返回或租约失效
```

等待、暂停、排队、中断任务可取消；无执行者时直接进入 `cancelled`。终态为 `completed`、
`cancelled`、`failed`、`budget_exhausted`、`unrecoverable`，只读保留历史，不能原地恢复。
`completed` 的实际结果可能是答案，也可能是证据不足，前端按 `response.status` 展示。
暂停若与已完成的最终校验竞争，最终结果允许先提交；不会为了显示暂停而丢弃已确认答案。
取消若先提交，则禁止随后发布答案。

PostgreSQL 通过调查行锁串行化状态命令；执行者持有 `owner + epoch + lease_until`。
默认租约十五秒，调度器每 250 毫秒巡检并为活跃执行更新租约；每个执行边界也检查所有权。
写入必须匹配 owner/epoch 且租约未到期。接管时 epoch 递增，旧执行者的迟到结果无法写入或继续。
尚未过期的租约不能被新服务抢走；硬崩溃后需等待租约过期。系统时间应稳定，时钟倒退可能延迟接管。

调度器、旧 API、搜索和问答在同一服务内共用并发 admission；后台任务持有槽位直到阻塞调用返回。
同一 PostgreSQL 数据库中的执行器参与租约竞争。服务进程各自管理检索并发额度。服务启动只自动推进已排队/已提交恢复的任务；
识别出的 `interrupted` 任务等待用户点击继续，避免启动服务便意外产生新模型费用。

工作线程构造或启动失败时，原检查点保留为 `interrupted / worker_start_failed`；释放对应 epoch 的
admission，取消已先提交时转为 `cancelled`。死线程不再续租，清理只释放自身代次的槽位，不能删除
后来的执行者。资源恢复后由用户继续或取消，不在后台循环重启失败任务。

生产和合成演示入口都使用 `service.server.create_server`。首次正常关闭先设置执行器停止信号，
停止派发并让 SSE 在下一次轮询退出，然后进入 Uvicorn 的连接排空和 lifespan 清理。HTTP 排空上限
五秒，执行器等待所有工作线程的总上限另为五秒；健康本地数据库下，暂停/等待订阅回归在两秒内退出。
能及时返回的调用先保存结果再暂停。超出关闭期限的阻塞调用不承诺被打断；停止续租后仍按租约失效、
未知结果不自动重试的规则处理。自定义 ASGI 启动器必须使用这个入口，或在排空连接前调用
`begin_shutdown()` 并配置有界排空；只把应用交给未经协调的裸 `uvicorn.Server` 不具备该关闭保证。

## 数据合同和检查点

数据库版本记录在 PostgreSQL 的 `schema_migrations`。任务、检查点、事件和调用尝试含有
`schema_version=1`，附属记录使用外键级联删除。旧 SQLite 的处理见[切换说明](identity-access-audit-p0.md#从-sqlite-切换)。

| 合同 | 必需内容 |
| --- | --- |
| `runs` | run_id、创建幂等键、原问题、补充列表、模型 ID、Agent 配置指纹、文档快照、预算配置、状态/原因、控制版本、执行者/代次/租约、累计主动时间、当前 wait_id、结果、事件游标 |
| `checkpoints` | 每个任务最新的检查点、revision、阶段、可恢复 Agent 状态、已保存模型/检索结果、进度 recorder 状态、已应用补充条数 |
| `events` | `(run_id, seq)` 唯一键、schema 版本、kind 和 payload；与状态/检查点在同一事务内提交 |
| `attempts` | 唯一调用 ID、run_id、epoch、kind、started/completed/failed/unknown、开始/结束时间、结果或固定错误码 |
| `commands` | `(run_id, request_id)` 唯一键与规范化请求内容；阻止网络重试重复执行 |

检查点采用明确白名单的 JSON 类型编码，保存候选全文、已读证据及编号、搜索去重集合、模型/搜索/
读取次数、累计估算输入 token、规划/评估结果、待复核答案、复核次数和反馈、已验证动作等。
恢复时直接加载这些状态，**不从初始问题重新跑循环，也不靠 SSE 事件重建执行**。
原问题与各轮补充分别存储；模型输入包含累积补充。补充后重新建立可选需求计划/覆盖评估，保留证据、
调用历史和预算；重新规划同样消耗模型预算。检查点不保存 SDK、线程、网络对象、密钥或 reasoning 字段。

普通调查的检查点还记录本轮意愿、对应补充序号、可复用候选、搜索状态和纠正次数。
格式纠错的累计次数与固定反馈同样保存；已保存的错误模型结果会复用并校验，
只在原剩余额度内发起新的纠错调用，不重发原调用。用户补充清除旧输出的待处理反馈，
保留累计纠错次数。旧记录缺少这些字段时可按默认值读取，不改写原配置指纹。
等待时在同一事务保存 `wait_id`、问句和[含概览的响应](agent.md#普通调查的任务澄清)。
刷新、重启或重新订阅只读取已保存结果。提交仍只发送 `request_id`、`version`、`wait_id` 和 `text`。
服务端核对权限、版本、等待标识与幂等请求，将当时展示的有序概览复制到对应历史条目，清空当前等待。
例如演示中提交“所有”后，`supplements` 中的条目如下，示例省略实际生成的等待编号。

```json
{
  "question": "想了解哪种口令？",
  "text": "所有",
  "clarification_preview": [
    {"label": "登录口令", "summary": "星桥演示账户用固定口令登录。", "candidate_ids": [1]},
    {"label": "动态口令", "summary": "星桥演示令牌提供一次性动态口令。", "candidate_ids": [2]}
  ]
}
```

普通决策把系统提供的方向和用户回复分开，复核时按展示顺序编号，以便理解“第二个”。
新补充不会重置搜索、读取、调用次数或令牌。旧记录缺少概览时按无概览处理，无需迁移数据库。
普通调查提示词及合成演示指纹已更新。上线前检查非终态调查并保留原部署和数据库备份。
在新服务上向不兼容的等待提交补充会返回 409 `snapshot_or_model_mismatch`，原等待不变。
应切回匹配的旧快照继续，不能重写指纹。其他恢复路径仍会在领取执行权时检查配置。

| 持久阶段 | 恢复行为 |
| --- | --- |
| `decision` | 继续下一次模型决策；先检查累计步数、时间、token 与上下文大小 |
| `model_result` | 消费已保存的模型正文或固定错误码，不重发模型请求 |
| `dispatch` | 执行已验证动作；搜索在实际调用前登记尝试和预留计数 |
| `search_result` | 将已保存段落应用到候选映射，不重复检索 |
| `model_call` / `search_call` | 只证明调用已登记；进程失联后标为结果未知，不自动重试 |
| `finished` | 终态，只读查看或清理 |

模型调用在发出前将尝试、预留调用/token 预算和开始事件一起提交；返回后先持久化正文，再解析/分派。
内部重试的等待与请求开始观察在逻辑调用返回前即时保存，并通过同一持久事件订阅发布。
刷新或重新订阅可查看当前重试与历史；这些保存仍保持 `model_call` 阶段和同一未完成尝试，
不增加模型调用数，也不把未知结果变为可恢复结果。观察不包含供应商错误正文。
检索也先保存结果，再应用候选。读取已保存候选没有外部副作用，其完成尝试与证据更新同事务提交；
纯本地校验/读取若在提交前崩溃，可从前一个可靠边界重复计算。每个边界只保留最新检查点，历史事件和
有限预算内的调用结果保留到清理。

如果“外部请求已成功、结果尚未提交”时崩溃，无法区分未发送与已完成，状态为
`unrecoverable / call_outcome_unknown`。本版选择保留记录并引导新建调查，不自动重试未知调用，
不承诺外部调用 exactly-once 或不会重复计费。尝试是一次 Agent 逻辑模型/检索调用；供应商客户端的
内部 HTTP 重试、检索内部 embedding/rerank 请求沿用原配置，不逐一作为独立 Agent 尝试统计，也不能
从模型调用次数推算账单。恢复不重放已保存调用，但新建任务及供应商重试仍可能产生重复费用。

## 预算、超时与快照

- `model_calls/search_calls/read_calls/prompt_estimated_tokens` 随任务累计，暂停、补充、刷新和重启均不清零。
  token 是现有估算输入量；输出上限由生成器配置控制，并不伪称提供供应商实际 token 账单。
- `max_seconds` 是主动执行预算，包含模型/检索阻塞、客户端重试等待和本地处理；排队、用户等待、已暂停
  及服务离线不计入正常主动时间。心跳和边界事务累积时间；硬崩溃到租约失效的未知尾段保守计至租约到期，
  最多多扣一个租约窗口，避免反复杀进程获得免费执行时间。
- 单次 provider timeout 与调查累计时间独立。沿用既有 provider timeout 和 generation control，
  预算/取消在边界检查；不承诺立即打断同步调用、严格墙钟截止或即时停止计费。长检索内部调用也受其
  provider 的超时/重试配置约束，返回后若主动预算已耗尽，保留结果但不发布未经完成校验的答案。
- 创建时绑定模型 ID、Agent/生成器/提示词/预算指纹及已发布文档清单快照。生产服务固定物理 Milvus
  集合，快照包含发布文档记录、分块、稀疏词表和 embedding profile；别名重新发布不会把存量调查
  静默切到新集合。Agent 指纹另绑定实际装配的 embedding/rerank 模型、解析后的请求端点、查询指令、
  维度、启用状态及重试/退避/超时/传输合同；显式 API key 不进入指纹，数据库只保存摘要。
  实际 embedding 模型必须匹配当前已发布文档 profile 的 `Qwen/Qwen3-Embedding-8B`，不匹配在
  装配时拒绝。检查点包含完整候选及已读证据，因此原引用内容可继续查看。
- 服务重启使用不同模型、关键配置或文档快照时，恢复被终止为 `snapshot_or_model_mismatch`。
  [受控发布](controlled-library-releases.md)按调查创建时的版本挂载历史集合，登记前的调查按原快照匹配。
  使用旧清单启动时，可通过原发布配置恢复尚未判为终态的任务。
  已发布集合须按仓库发布约定保持不可变；外部直接原地修改数据库不在快照保证范围。
- 修复基线 `63147d6` 及更早的生产调查没有实际检索客户端指纹，无法事后证明兼容；升级后保留历史，
  恢复按不匹配拒绝，不自动猜测或迁移。离线合成后端也需要匹配创建调查时的配置和演示版本。

## API 与重试合同

| 请求 | 作用 |
| --- | --- |
| `POST /api/investigations` | `{request_id, query, library_id, model?}`，立即返回稳定 run_id 和状态，不等待调查完成 |
| `GET /api/investigations` | 最近一百条摘要；无证据正文 |
| `GET /api/investigations/{id}` | 状态、控制 version、当前 wait_id、完整历史、引用、usage、cursor、检查点边界和脱敏尝试元数据 |
| `POST /api/investigations/{id}/pause` | `{request_id, version}` 合作式暂停 |
| `POST /api/investigations/{id}/resume` | `{request_id, version}` 从 paused/interrupted 继续 |
| `POST /api/investigations/{id}/cancel` | `{request_id, version}` 取消；与暂停不同的终态 |
| `POST /api/investigations/{id}/supplement` | `{request_id, version, wait_id, text}`，只接受当前等待阶段 |
| `GET /api/investigations/{id}/citations/{citation_id}` | 按当前权限读取一条引用 |
| `GET /api/investigations/{id}/events?after=N` | 按序补收，单页最多 256 条，返回最后 seq 后继续取下一页 |
| `GET /api/investigations/{id}/stream?after=N` | SSE 补收并继续实时订阅；也接受 `Last-Event-ID`，存在时优先 |
| `DELETE /api/investigations/{id}` | 仅删除终态任务及其检查点、事件、调用结果和幂等记录 |

创建/控制请求相同 request_id 和相同内容返回当前调查，不重复执行；同键不同内容返回
409 `idempotency_conflict`。不同命令的旧 version 返回 409 `stale_run_version`；不匹配 wait_id
返回 409 `stale_clarification`；非法状态返回 409 `invalid_run_state`，终态返回 409 `run_is_terminal`；
不存在返回 404 `run_not_found`；无效字段/游标为 422。精确错误优先级以版本检查在前。
幂等键在任务保留期间有效，清理后不再保证旧键防重。

前端仅对暂停/取消的明确 `stale_run_version` 拒绝进行一次刷新：必须确认同一 run_id 从
queued/resuming 变为 running、版本恰增一且 wait_id/补充记录均未变化，才用新幂等键和新版本重提
原停止意图。其他控制、跨等待轮次、终态及多版本变化均不自动重提。网络结果未确认时只可重发完全
相同的本地幂等命令，不重发未知结果的模型或检索请求；补充永远保留原 wait_id。

SSE `id` 为任务内全局 seq，`run_event` 包含 schema_version/run_id/seq/kind/payload；kind 包括
state、progress、supplement。`progress` 的 invocation_id 在恢复后延续；前端丢弃重复 seq，发现缺口
重新获取完整状态。快照的 cursor 与检查点同一读事务；流始终从同一持久日志按游标读取，没有“历史
补收切换到内存队列”的丢事件窗口。进度展示可以延迟，订阅本身绝不推进、重试或取消模型调用。

能力接口以 `agent_persistence` 宣告持久调查。共享模式的新旧接口均检查用户与知识库权限。
`/api/investigate` 和 `/api/investigate/stream` 继续处理请求级调查。旧流断线会请求停止，追问另发请求。

## 本地数据与清理

共享模式只把调查运行数据写到 PostgreSQL。问题、补充和证据保存在调查记录，
审计只保存操作元数据。共享工作台在账号退出时移除已显示的内容并中止请求与订阅。

终态调查可通过带有效登录 Cookie 的 `DELETE /api/investigations/{run_id}` 清理。
请先取消活跃任务并等待进入终态。删除级联清理数据库记录，备份由部署方按自己的保留期管理。

## 验证命令与限制

```powershell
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

最后一项启动独立本地合成后端，验证创建/恢复/补充后立即暂停、真实刷新/断网、强制停止测试进程、
用同一数据库重启，再恢复并核对答案和引用。`tests/test_investigation_lifecycle.py` 另以真实 TCP
保持 paused/waiting_input 的 SSE 客户端打开，请求首次正常关闭并断言流、服务与执行器有界退出。测试使用独立 PG schema，截图和 trace 输出到忽略的 `frontend/test-results/`。Python 另覆盖模型
结果提交前/后崩溃、并发恢复、过期补充、预算、迟到结果、模型/索引不匹配及复核恢复。
这验证的是工程恢复合同，不是模型质量、吞吐或付费供应商的稳定性；没有重做 v2 审核或使用冻结 test。
