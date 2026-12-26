# EvidenceRAG · 带原文引用的中文知识库问答

想核对上线审批流程，或从操作手册里找故障处理步骤？在 EvidenceRAG 里选一个有权访问的知识库，用中文提问，再点开答案中的引用核对原文。复杂问题可以发起调查，查看系统查过哪些资料，也可以在同一条记录里补充信息、暂停后再继续。

[快速问答](#在共享工作台提问) · [管理自己的资料](#在工作台管理资料) · [团队使用](#团队使用与权限) · [看演示](#调查工作台) · [实测效果](#实测效果) · [安装与配置](#快速开始) · [技术实现](#调查与检索流程) · [规格目录](#openspec-文档目录结构)

## 在共享工作台提问

登录共享工作台后，默认进入「快速问答」。选择知识库，提问后点开答案中的引用，即可核对本轮用到的原文片段。支持查看版本原件的资料还可以点「打开原文」。如果某条回答有问题，可以在该轮标记「答错了」或「引用不支持」。获授权的管理员可在「资料管理 → 问答纠错」核对该轮答案和证据。[处理问答反馈](docs/knowledge-ingestion-pilot-operations.md#处理问答反馈)

在同一个库里追问时，系统会结合前文理解问题，再从该库当前发布的版本检索证据。刷新页面或切换知识库会开始新对话。需要分步查证或稍后继续时，可从顶部切换到「文档调查」。[快速问答说明](docs/answering.md#共享工作台的快速问答)

## 在工作台管理资料

管理员打开「资料管理」后，可在「切换知识库」中选择目标库。「文档目录」列出已发布的文档和各自的段落数，「版本检查器」显示当前生效版本。从目录点击「选择文档」，可以勾选需要下架的资料，再点「准备移除」预览变更。

### 从电脑上传文件夹

要更新一整套操作手册，在「上传资料」选择「文件夹」，选好目录来源和本地文件夹，再点「上传并解析」。如果只有几份 Markdown 或纯文本文件，可选择「文本文件」，选中文件后点击「准备导入」。

| 文件类型 | 系统怎样读取，成员怎样核对答案 |
|---|---|
| PDF | 按页读取文字，也能识别扫描页上的文字。成员点开答案引用，可以直接翻到对应页。 |
| Word（.docx） | 读取标题、段落和表格。成员可以看到引用出自哪一节、哪一段或哪张表。 |
| Excel（.xlsx） | 读取可见工作表，把每行的值和表头对应起来。成员可以核对数字来自哪张表、哪些单元格。公式取文件里已保存的结果。 |
| 图片（PNG、JPEG） | 知识库获准将图片发给识别服务并启用该功能后，系统可以提取截图或照片上的文字。成员可以打开原图核对。 |

上传文件夹后，在「检查解析结果」选中批次里的文件，点「核对原件与解析结果」对照原文。上传中断可重新选择原文件夹补传，解析失败的文件可重试。

点「准备发布」查看将新增、更新或移除的文档，核对后再点「确认发布」。刷新后，可回到同一知识库，在「版本检查器」打开仍有效的待发布草稿。发布后，新调查使用新版，已有调查保留原版本。如需撤回，可点「预览回滚」核对将恢复的版本，再点「确认回滚」。

### 让知识库跟上飞书和 GitHub 的更新

在「来源更新」点击「连接来源」。如果团队在飞书维护手册，可以选定知识空间页面及其子页面，或选一个云盘文件夹。如果手册放在 GitHub，可以指定仓库中的分支和目录。系统只读取选定范围的资料，团队仍在原处编辑。
GitHub App 可在工作台填写 App ID 并上传私钥，验证保存后供当前知识库的来源使用。私钥由后台加密保管。

接入后，系统会定期检查变动，管理员也可以点击「立即核对」。打开「查看最新差异」就能看到哪些资料新增、修改、移除或被跳过。管理员确认发布后，成员就能在新调查里查到更新。**Confluence 和 GitLab 目前没有自动同步入口**，这两处的资料可以先导出为上表支持的文件再上传，后续更新也需要重新上传。

[网页资料管理指南](docs/web-library-import.md) · [试点资料负责人操作说明](docs/knowledge-ingestion-pilot-operations.md)

## 团队使用与权限

- **如何共享知识库？** 管理员打开「资料管理 → 权限管理」，选中知识库，选择「所有用户」或勾选允许访问的成员，再点「保存权限」。[查看访问范围与来源限制](docs/web-library-import.md#管理知识库权限)
- **谁能查哪些资料？** 成员用自己的账号登录后，都可以查全员库里的资料，例如员工手册。项目库如果设为受限，只有获得该库授权的人才能查，管理员查看内容也需要相同的权限。每次调查只使用选中的知识库。
- **谁能看我的调查？** 普通成员只能查看自己发起的调查。比如成员调离项目后，管理员收回其项目库权限，该成员就无法继续之前的项目调查，也无法通过历史答案里的引用打开原文。
- **出了问题怎么追查？** 管理员可以查看操作记录，例如谁在什么时候给某人开通了项目库、谁发布了新版手册、谁把它恢复到了上一版。登录和关键调查操作也有记录。

项目已使用模拟资料和模型在本机验证账号隔离、收回权限、发布和回滚，也验证了从备份恢复账号、权限、调查记录及各版资料。[账号、权限与审计](docs/identity-access-audit-p0.md) · [内网试点与备份恢复](docs/managed-pilot-deployment.md)

## 调查工作台

产品演示涵盖资料上传与同步、带引用的快速问答，以及可暂停、恢复的文档调查。

https://github.com/user-attachments/assets/cc01a7ae-ad32-4741-8b00-461ed2b19075

[下载演示视频（82 秒，1080p）](docs/product-promo/evidencerag-product-promo-1080p60-compressed.mp4)

<details>
<summary>查看服务连接与模型选择</summary>

![连接服务后的调查工作台：左侧输入问题与选择模型，中间展示执行流程，右侧为检查器](docs/images/workbench-connected.png)

连接已配置的后端服务后，可选择 DeepSeek 或 GLM；每次调查固定使用所选模型，历史记录保留当次模型。

</details>

[体验模拟演示](#体验调查工作台) · [演示指南](docs/workbench-demo.md) · [连接服务与模型配置](docs/frontend.md)

## 调查与检索流程

**实验性文档调查**：在现有检索之上增加受限工具动作、补充搜索、追问、执行预算和调查记录。
工作台通过 `/api/investigations` 创建持久调查，支持补充信息、暂停与恢复；原请求级接口 `/api/investigate` 与 `/api/investigate/stream` 继续保留。已有真实链路与引用核验记录，系统质量和稳定性仍待评测；模拟演示不代表模型效果。
运行方式和单轮 RAG / 固定流程 / Agent 对照入口见[文档调查说明](docs/agent.md)，
当前行为和后续工作分别见[功能规格](docs/index.md)和[路线图](docs/roadmap.md)。

### 文档调查：搜索、读取，再决定下一步

连接服务后，工作台将问题和选定的模型交给后端。一次调查固定使用该模型；模型提出动作，程序验证后执行。搜索先返回候选编号与摘要，只有读取过的完整段落才能作为答案引用。

```mermaid
flowchart LR
    Q([问题与调查模型]) --> LOOP

    subgraph LOOP[调查循环]
        direction TB
        D[决定下一步] -->|需要资料| T[文档工具<br/>搜索候选 / 读取段落]
        T -->|更新信息| D
    end

    LOOP -->|提交答案| V[校验格式与引用]
    V -->|通过| A([返回答案与引用])

    classDef input fill:#eff6ff,stroke:#8ba4c2,color:#243b53
    classDef process fill:#ffffff,stroke:#8ba4c2,color:#243b53
    classDef tool fill:#eef8f5,stroke:#83aaa0,color:#28594e
    classDef answer fill:#eef8f5,stroke:#83aaa0,color:#28594e
    class Q input
    class D process
    class T tool
    class V,A answer
    style LOOP fill:#f8fafc,stroke:#cbd5e1,color:#475569
```

图中保留形成答案的主线；调查循环可多次选择搜索或读取，并不要求两种动作固定交替。未返回答案时，工作台会展示对应状态：

| 调查状态或结束情况 | 页面反馈 |
|---|---|
| 缺少必要信息 | 追问需要补充的内容 |
| 证据不足 | 说明无法支撑结论 |
| 预算耗尽或取消 | 展示停止原因，保留已完成记录 |
| 因故障或校验失败结束 | 展示错误原因，不发布未通过校验的答案 |

工作台通过 SSE 展示执行进度，最终呈现答案、追问或终止原因；网页进度流与供应商是否流式生成无关。
图中展示基本调查流程。需求规划和答案复核是独立、默认关闭的可选能力，见[调查合同](docs/agent.md)。格式和引用校验通过不代表结论已通过独立质量验收；预算与取消在调用边界检查，不保证立即停止正在进行的模型调用。

### 什么时候需要追问？

根据[普通调查的澄清规则](docs/agent.md#普通调查的任务澄清)，一旦明确了主题，系统就会先查资料。模型判断补充信息能显著改善回答时，系统会先展示相关资料的概览，再问一个具体问题。没有相关命中时，可能会询问别名。

```mermaid
flowchart TD
    A([接收用户问题]) --> B{有可检索的主题吗？}
    B -->|否| C[引导用户明确目标]
    B -->|是| D[初步检索或复用已有结果]
    D --> E{用户希望直接执行<br/>或无法继续补充吗？}
    E -->|是| F([查证资料并回答])
    E -->|否| G{继续追问能否<br/>显著改善回答？}
    G -->|否| F
    G -->|是| H[展示检索概览<br/>并提出一个问题]
    H --> I[用户补充信息]
    C --> I
    I --> B

    classDef input fill:#eff6ff,stroke:#8ba4c2,color:#243b53
    classDef decision fill:#fff8e7,stroke:#d9a441,color:#78350f
    classDef action fill:#eef8f5,stroke:#83aaa0,color:#28594e
    class A,C,H,I input
    class B,E,G decision
    class D,F action
```

例如，用户问“口令”时，如果资料同时涉及登录口令和动态口令，系统会先简述两者，再问想了解哪一种。用户可以回复“所有”或“我也不知道”。系统识别出用户希望继续后，会查证资料并按证据覆盖范围回答。模型仍可能误解意愿或漏掉某个方向。

### 可暂停、可恢复的文档调查

跨文档调查可能需要等待用户确认环境信息，也可能暂时中断。连接启用持久调查的后端后，每次调查都有稳定编号，服务会保存问题、补充信息、执行进度、已读证据和引用，之后可在同一调查中继续。

| 场景 | 工作台操作与行为 |
|---|---|
| 模型需要更多信息 | 在原调查填写信息，点击“提交补充并继续”；保留已有证据与调用记录 |
| 暂时停止调查 | 点击“暂停调查”，等待“正在暂停”变为“已暂停”；点击“继续调查”后接着执行 |
| 刷新页面或网络断开 | 重新连接后加载历史并补收进度；断开页面不会取消后台调查，也不会因重新订阅而重复执行 |
| 服务重启后继续 | 使用同一数据库、模型、关键配置和文档快照重启，从“运行历史”选择可恢复的调查并点击“继续调查” |

暂停会等待当前模型或检索调用返回并保存结果，不保证立即打断调用。恢复从已保存的执行位置继续，复用已保存的调用结果与证据编号，累计预算不会清零。**取消是终止操作，取消后的调查不能继续。**

若进程在外部调用结果保存前退出、无法确认调用结果，或恢复时模型、关键配置、文档快照不匹配，系统会拒绝继续并保留历史，需要新建调查。当前恢复能力已通过本地合成依赖的工程验证，真实供应商稳定性与模型质量仍需单独评测。

使用方式见[启用文档调查](#启用文档调查)；无需密钥即可按[完整演示](docs/resumable-investigations.md#启动与完整演示)体验“追问 → 补充 → 暂停 → 重启服务 → 继续 → 查看引用”。接口、状态与数据清理详见[可恢复调查说明](docs/resumable-investigations.md)。

### 共用检索流程

技术文档中，命令和参数名需要精确匹配，同一个问题又可能有不同说法。系统分别按关键词和含义查找，再合并候选，用重排模型判断哪些段落更相关。独立检索、单轮问答和调查中的每次搜索都复用这条路径。

```mermaid
flowchart LR
    Q([一次检索请求]) --> D[语义检索<br/>按含义查找]
    Q --> K[关键词检索<br/>匹配命令与参数]
    D --> F[合并结果<br/>综合两路排名]
    K --> F
    F --> R[模型重排<br/>相关段落优先]
    R --> O([返回候选段落<br/>附来源与耗时])

    classDef input fill:#eff6ff,stroke:#2563eb,color:#172554
    classDef search fill:#ecfdf5,stroke:#059669,color:#064e3b
    classDef rank fill:#fffbeb,stroke:#d97706,color:#78350f
    classDef output fill:#f0fdfa,stroke:#0f766e,color:#134e4a
    class Q input
    class D,K search
    class F,R rank
    class O output
```

检索评测使用本地下载的 TiDB 文档，共享工作台使用所选知识库已发布的资料。文档提前完成分块与索引，查询时只检索相关段落，不把整套文档交给模型。图中两条检索分支表示不同信号，当前实现按顺序执行。

| 使用方式 | 接口 | 检索之后 |
|---|---|---|
| 独立检索 | `/api/search` | 返回段落、来源和耗时 |
| 单轮问答 | `/api/ask` | 在长度预算内选入完整段落，生成答案并检查引用是否来自本次证据；证据不足时拒答 |
| 共享工作台快速问答 | `/api/quick-answers` | 在所选库中提问或追问，返回本轮证据，按回答保存反馈 |
| 持久文档调查 | `/api/investigations`、`/api/investigations/{id}/stream` | 按需搜索与读取，支持原地补充、暂停、进度重连与服务重启后恢复 |
| 请求级文档调查 | `/api/investigate`、`/api/investigate/stream` | 先查看候选摘要，再按需读取完整段落；可补充搜索、追问或结束，过程受预算约束，不支持持久恢复 |

## 项目亮点

- **用实验支撑检索选型**：对比关键词检索、语义检索、融合与重排，结合配对检验和置信区间评估收益，并通过扩展干扰语料改善小语料评测的区分度。
- **实现可追溯的文档调查 Agent**：模型按需搜索与读取证据，程序约束工具动作、执行预算和引用来源，工作台支持逐次查看调用记录与原文。
- **支持暂停与恢复调查**：追问后在原调查补充信息，暂停后继续，刷新或服务重启后找回记录；已保存的调用结果可复用，证据编号与累计预算延续。见[暂停与恢复](#可暂停可恢复的文档调查)。
- **用对照评测检验调查的收益**：使用同一组问题，比较普通单轮问答、预先规划的固定流程和动态调查 Agent。结合逐条审核，衡量任务完成情况、答案是否有原文依据、追问或拒答是否合理，以及耗时和模型调用次数。评测工具已实现，Agent 的整体收益仍待系统性验证。见[对照与审核说明](docs/agent.md#三种方法的对照入口)。
- **维护离线评测与在线行为的一致性**：显式控制词法权重、融合排序和截断规则，结合增量索引、缓存复用及跨平台 CI，让实验结果能够对应实际实现。

## 实测效果

<!-- BEGIN TIDB-EVAL-SUMMARY -->
在 **450 篇 TiDB 文档、980 条测试问题**上，比较以下检索方案。问题和相关性标签由同一模型生成、验证和判断，属于合成评测，不是人工标注。

**首条命中率**：排在第一位的段落是否包含可完整回答问题的证据，不是生成答案的正确率。

| 检索方案 | 首条命中率 | 95% 置信区间 |
|---|---:|---:|
| 关键词检索 | 66.0% | [62.6%, 69.5%] |
| 语义检索 | 78.9% | [75.9%, 81.9%] |
| 两路结果融合 | 76.4% | [73.4%, 79.5%] |
| 融合 + 模型重排 | 93.5% | [91.6%, 95.2%] |

<details>
<summary>统计依据与评测边界</summary>

预声明主指标 nDCG@10 衡量前列结果的相关性和排序。重排相对仅融合的差值为 **0.1177 [0.1019, 0.1340]**（配对 95% CI），Holm 校正 p = 0.0004†。本次检验检测到差异；方向以差值为准。
490 组「直接提问 / 换种说法」先在组内取均值，CI 与检验按 245 个来源文档簇重采样。† 表示蒙特卡洛估计触及分辨率下限，不是严格的概率上界。
完整方法和限制见 [评估文档](docs/evaluation.md)。

</details>
<!-- END TIDB-EVAL-SUMMARY -->

本项目不假设“模型更大就一定更好”或“融合一定胜过单路检索”。除上面的领域内评测，还用带上游证据标注的 CRUD-RAG 新闻基准做消融实验，区分观察到的改进与抽样不确定性。

<details>
<summary>查看完整消融表与统计口径</summary>

<!-- BEGIN ABLATION-SUMMARY -->
由 `scripts/sync_ablation_docs.py` 从完整本地缓存离线重算；差值均为前者减后者。
CRUD 使用 5,681 篇文档；原单证据任务为 800 条，重排按实际 gold 数对全部 2,394 条分层。
TiDB 分块是独立的 source-level known-item 实验，不与 CRUD 文档级结果混合。

| 比较 | 指标与范围 | 差值 | 配对 95% 置信区间 | p 值 | 检验口径 |
|---|---|---:|---:|---:|---|
| 语义检索 vs 关键词检索 | R@1（原单证据任务） | +2.12pp | [-1.00, +5.25]pp | 0.1986 | 双尾精确 McNemar；原始 p |
| 两路融合 vs 关键词检索 | R@1（原单证据任务） | +4.00pp | [+1.62, +6.50]pp | 0.0016 | 双尾精确 McNemar；探索性原始 p |
| 融合 + 重排前 50 vs 仅融合 | hit@1（实际 1 个 gold） | +6.06pp | [+3.34, +8.78]pp | 0.0003 | 双尾精确 McNemar；效益十二项 Holm |
| 重排前 100 vs 前 50（arity=1） | hit@1（实际 1 个 gold） | +0.00pp | [+0.00, +0.00]pp | 1.0000 | 双尾精确 McNemar；深度六项 Holm |
| 重排前 100 vs 前 50（arity=2） | hit@1（实际 2 个 gold） | +0.00pp | [+0.00, +0.00]pp | 1.0000 | 双尾精确 McNemar；深度六项 Holm |
| 重排前 100 vs 前 50（arity=3） | hit@1（实际 3 个 gold） | +0.00pp | [+0.00, +0.00]pp | 1.0000 | 双尾精确 McNemar；深度六项 Holm |
| 向量 1024 维 vs 4096 维 | R@1（原单证据任务） | -0.50pp | [-1.62, +0.62]pp | 0.6839 | 单尾配对 bootstrap；六项 Holm |
| 向量 64 维 vs 4096 维 | R@1（原单证据任务） | -4.25pp | [-6.38, -2.00]pp | 0.0006† | 单尾配对 bootstrap；六项 Holm |
| TiDB 分块 tidb-chunk-t256-h384-v1-vs-tidb-chunk-t400-h600-v1 | origin-source MRR@10 | +0.0080 | [-0.0049, +0.0206] | 0.2239 | 双尾来源簇配对 bootstrap；两项 Holm |
| TiDB 分块 tidb-chunk-t800-h1200-v1-vs-tidb-chunk-t400-h600-v1 | origin-source MRR@10 | -0.0125 | [-0.0262, +0.0009] | 0.1406 | 双尾来源簇配对 bootstrap；两项 Holm |

差值区间使用 10,000 次重采样、seed=0；TiDB 按来源簇重采样，其余按查询配对。
MRL 保留历史的单尾退化检验及完整六项比较族；R@1 在这组单证据任务上仍是二元指标。
† 表示 Holm 结果继承蒙特卡洛分辨率下限。未检出差异不证明等价或对小效应有足够功效。
融合对 BM25 的历史比较来自同批数据上的融合选型，原始 p 未校正该选择，按探索性结果解释。
词法 analyzer 只保留描述性比较；其原始表、重排完整族和历史报告见详细评估文档。
<!-- END ABLATION-SUMMARY -->

</details>

完整结果与同步命令见[评估文档](docs/evaluation.md#消融摘要的离线重算)。

## 快速开始

以下命令均在仓库根目录运行。模拟演示需要 Node.js 22.12+ 和 npm；后端服务与 Python 测试需要 Python 3.13 和 [uv](https://docs.astral.sh/uv/)。

**后端默认只启用检索，问答与文档调查需分别开启；** 真实回答的引用可定位到本次证据，格式或引用不合法时不发布答案。

### 体验调查工作台

```bash
npm --prefix frontend ci
npm --prefix frontend run dev
```

打开 [调查工作台](http://127.0.0.1:5173/workbench/)，点击“运行演示”。默认按预设场景展示调查过程，不调用模型，不需要密钥、语料或后端服务。

本地生产构建预览及“完整调查、需要补充信息、证据不足”的操作见[演示指南](docs/workbench-demo.md)。连接自己的服务与模型配置见[工作台说明](docs/frontend.md)。

**体验跨进程恢复**：构建前端并配置测试 PostgreSQL 后运行
`.venv/Scripts/python.exe scripts/serve_investigation_demo.py`，然后在工作台登录。
原创合成后端支持追问、补充、暂停、重启后继续及查看引用。
准备命令和逐步验收见[完整演示](docs/resumable-investigations.md#启动与完整演示)。

### 运行测试

```bash
uv sync --extra dev --extra service --python 3.13
uv run pytest
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
uv run mypy
```

测试使用合成数据。持久调查、权限与审计的集成回归使用测试 PostgreSQL，配置见[复验命令](docs/identity-access-audit-p0.md#离线复验)。`service` 安装 HTTP 层依赖，不会调用外部模型。

### 启动检索服务

首次运行需要获取语料并建立索引，这不是开箱即用的离线演示。

1. 按[数据准备说明](DATA_LICENSE.md#3-如何在本地获得数据)下载 TiDB 文档。下载脚本使用 PowerShell；Linux/macOS 需安装 `pwsh`。
2. 在本地 `.env` 配置服务商提供的 `Embedding_BASE_URL`、`Embedding_API_KEY`、`Embedding_MODEL_NAME`，以及 `ReRank_BASE_URL`、`ReRank_API_KEY`、`ReRank_MODEL_NAME`。当前验证过的模型为[核心工程](#核心工程)中列出的 Qwen3 模型，其他端点需单独验证。
3. 安装本地存储依赖，先预览构建计划，再显式开启付费嵌入和索引发布：

```bash
# 显式安装 Lite，覆盖 Windows 上 pymilvus 不自动安装它的情况
uv run --extra service --extra milvus --with milvus-lite==3.2.0 \
  python scripts/build_index.py --dry-run

# 新增向量会调用付费 embedding API
uv run --extra service --extra milvus --with milvus-lite==3.2.0 \
  python scripts/build_index.py --embed --publish

uv run --extra service --extra milvus --with milvus-lite==3.2.0 \
  python scripts/serve.py --local
```

打开 **http://127.0.0.1:8000** 进入检索页面。默认每次查询调用 embedding 和 rerank API，可能产生费用。已有完整评估缓存时，可用 `--query-cache` 启动不调用模型的限定查询服务，见[缓存演示说明](docs/evaluation.md#缓存演示与文档同步)。

本地代理可能干扰 Milvus Lite 连接；请把 `127.0.0.1,localhost` 加入 `NO_PROXY` / `no_proxy`。

### 启用单轮问答

另在 `.env` 配置 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL_NAME`，并显式启用：

```bash
uv run --extra service --extra milvus --with milvus-lite==3.2.0 \
  python scripts/serve.py --local --enable-generation
```

页面可切换“问答 / 检索”。问答会额外调用 chat API，产生费用；`--enable-generation` 不能和 `--query-cache` 一起使用。模型端点须支持 JSON mode 与 `max_completion_tokens`，不支持时直接报错，不会自动改成无输出上限请求。生成阶段的指定 HTTP 错误（含 401）和网络瞬态故障默认阶梯重试，可能长时间等待并重复计费；用 `--generation-retries 0` 关闭，详见[重试策略](docs/answering.md#生成重试)。

### 启用文档调查

从空库开始上传文件，请按[网页资料管理的首次配置](docs/web-library-import.md#第一次使用)启动支持资料管理的服务。已有共享库可按[受控发布指南](docs/controlled-library-releases.md)登记现有版本。团队部署见[内网试点指南](docs/managed-pilot-deployment.md)。

使用已发布的索引启动调查服务时，完成 embedding/rerank 配置，在本地 `.env` 设置 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL_NAME`，然后启动后端。

```bash
uv run --extra service --extra milvus --with milvus-lite==3.2.0 \
  python scripts/serve.py --libraries indexes/service-libraries.json --enable-agent
```

按[共享服务部署指南](docs/identity-access-audit-p0.md)配置 PostgreSQL、创建账号并登记知识库，构建前端后在服务的 `/workbench/` 登录。
共享模式启用 Agent 时，调查与检查点保存在 PostgreSQL，可暂停并在服务重启后继续。

每次调查可能产生多轮模型与检索调用及相应费用。要在共享工作台使用默认的「快速问答」，请在上述启动命令中加上 `--enable-generation`，该选项也启用单轮问答接口。调查服务与 `--query-cache` 互斥。模型选择见[配置调查模型](docs/frontend.md#选择调查模型)，执行预算和可选规划、答案复核见[调查说明](docs/agent.md)。

## 核心工程

| 能力 | 实现 |
|---|---|
| 文档处理 | 按 Markdown 标题分块，合并过短内容，保护代码块和表格 |
| 检索与重排 | 字符 bigram BM25 + Qwen3-Embedding-8B；RRF 合并排名，Qwen3-Reranker-8B 重排 |
| 增量与缓存 | 内容哈希识别变化，复用未变化的文档向量；模型结果缓存可断点续跑 |
| 索引发布 | 本地索引构建并校验后切换别名，服务启动时核对词表与索引状态。受控库在 PostgreSQL 中切换生效版本，并记录发布及回滚操作 |
| 身份、授权与审计 | 成员按账号和知识库权限查资料，打开旧引用时也要有权访问。管理员可追查授权、发布和回滚等操作 |
| 网页资料管理 | 管理员新建独立受限知识库，查看已发布资料，预览导入或移除变更，确认后发布，也可回滚到上一生效版本 |
| 多来源知识接入 | 管理员可上传整个文件夹，也可让系统定期检查飞书和 GitHub 的资料变化。核对后确认发布，答案可引用当时版本的原件 |
| 试点备份与恢复 | 一并备份 PostgreSQL 数据、Milvus 各版资料和启用目录导入后的受管原件，并在独立环境中验证访问权限、旧引用和新检索 |
| 接口解耦 | 通过统一接口替换模型服务和数据库；Milvus Lite 已验证，TiDB 适配器仍待真实实例验证 |
| HTTP 与进度 | 独立检索、单轮问答与文档调查各有接口；调查实时推送执行进度，检索各阶段与生成耗时分别记录 |
| 检索失败定位 | 离线检查相关资料未进入候选，还是已找到但排名过低；分类汇总，帮助判断应改进资料检索还是结果排序 |
| 问答边界 | 在长度预算内选入完整段落，检查答案引用是否来自本次证据；区分证据不足与运行故障，答案不自动落盘 |
| 受限调查 | 只允许搜索和读取文档；每次请求固定模型，支持追问、补充检索和执行预算，取消后在调用边界停止后续执行 |
| 持久调查 | PostgreSQL 检查点、调用尝试和有序事件；执行与订阅分离，支持原地补充、合作式暂停和服务重启后恢复，累计预算与快照校验防止不安全继续 |
| 调查工作台 | 展示逐次搜索与读取记录，点击答案引用对照原文；支持模型选择和模拟演示 |
| 质量门禁 | Python 使用 pytest、ruff、严格类型检查及 Ubuntu / Windows 双系统 CI；前端使用单测、构建与合成浏览器回归 |

<details>
<summary>模块地图：想看某一层的代码从哪里进</summary>

| 目录 | 职责 | 主要文件 |
|---|---|---|
| `src/zhrag/chunking/` | Markdown 两阶段分块，保护代码块与表格 | `markdown.py` |
| `src/zhrag/lexical/` | 字符 n-gram 分析器、Okapi BM25、客户端稀疏向量 | `analyzers.py`、`bm25.py`、`sparse.py` |
| `src/zhrag/retrieval/` | RRF 融合、在线编排（两路各 100 → 本地融合 → 请求 100 / 应用 50 的重排）、Protocol 接缝 | `fusion.py`、`online.py`、`adapters.py` |
| `src/zhrag/store/` | 与厂商无关的 VectorStore Protocol；Milvus 与 TiDB 两个惰性导入的适配器 | `base.py`、`milvus.py`、`tidb.py` |
| `src/zhrag/providers/` | embedding / rerank / chat 客户端、缓存与数据和配置版本校验；在线生成另有直连传输、可选流式、独立重试和模型身份校验 | `http.py`、`cache.py`、`answering.py`、`direct.py`、`streaming.py`、`model_identity.py` |
| `src/zhrag/answering.py` | 单轮证据问答：完整段落预算、引用来源校验、拒答与故障分离 | 合同见 [docs/answering.md](docs/answering.md) |
| `src/zhrag/agent.py` | 受限调查循环、证据读取与执行预算；可选需求规划、覆盖门禁和答案复核 | `agent_planning.py`、`agent_answer_review.py`；合同见 [docs/agent.md](docs/agent.md) |
| `src/zhrag/service/` | FastAPI 应用、调查 SSE、脱敏检索 trace 合同、HTTP 基准 | `app.py`、`agent_stream.py`、`observability.py`、`bench.py`、`static/index.html` |
| `frontend/` | React 工作台，提供调用记录、引用阅读、模型选择、登录与资料管理 | 使用方式见 [docs/frontend.md](docs/frontend.md) |
| `src/zhrag/eval/` | 指标（R@k / MRR / nDCG / bootstrap CI / 精确 McNemar / Holm）、CRUD-RAG 语料重建、TiDB 合成评测集生成、pooling、qrels 与质量报告 | `metrics.py`、`crud.py`、`qgen.py`、`pool.py`、`tidb_quality.py` |
| `src/zhrag/eval/agent_*.py` | 任务草稿与引文核验、单轮问答 / 固定流程 / Agent 对照、审核后生成质量报告 | `agent_task_drafts.py`、`agent_comparison.py`、`agent_review.py` |
| `src/zhrag/eval/tidb_bad_cases.py` | 根据固定的检索结果与相关性标注，区分未召回和排序失败，输出聚合报告 | 命令入口：`scripts/evaluate_tidb_bad_cases.py` |
| `src/zhrag/ingest.py` | manifest 校验、内容哈希变更检测、文档级增量 | — |
| `src/zhrag/io_utils.py`、`tokens.py` | 唯一的 UTF-8 文件出入口；按 Qwen3 tokenizer 标定的 token 估算 | — |
| `scripts/` | 构建、评测、基准、文档同步的命令行入口，付费步骤全部需显式开启 | `build_index.py`、`serve.py`、`evaluate_*.py`、`sync_*_docs.py` |
| `tests/` | 使用合成数据，持久调查和权限集成测试使用专用 PostgreSQL | — |

</details>

<!-- BEGIN QUALITY-GATE-STATUS -->`pytest` 1,779 passed；ruff 和 mypy 作为独立门禁。<!-- END QUALITY-GATE-STATUS -->

<!-- BEGIN M8-README-HEADLINE -->本机 HTTP 基准（980 次正式请求，并发 1，查询向量走本地缓存、未启用重排，不含模型调用耗时）：p50 197.4 ms，p95 228.3 ms，吞吐 4.97 QPS，成功 980/980。<!-- END M8-README-HEADLINE -->

p95 表示约 95% 请求不超过该耗时。这是本机基准，不是公网服务承诺；**检索质量实验启用了重排，当前性能基准未启用，两者不是同一配置**。

## OpenSpec 文档目录结构

每项功能的现行需求和验收场景都写在 `openspec/specs/<能力>/spec.md` 中。可从[当前规格](docs/index.md#当前规格)按功能名称打开对应文档，修改需求时请参阅 [OpenSpec 变更流程](docs/development/openspec.md)。

```text
openspec/
├── config.yaml                             # 项目配置
├── specs/                                  # 现行规格
│   ├── access-control/spec.md              # 共享访问控制
│   ├── agent-investigation/spec.md         # 调查执行
│   ├── answering/spec.md                   # 快速问答
│   ├── audit/spec.md                       # 管理审计
│   ├── cross-library-search/spec.md        # 跨库搜索
│   ├── document-parsing/spec.md            # 多格式解析
│   ├── feishu-ingestion/spec.md            # 飞书只读接入
│   ├── github-ingestion/spec.md            # GitHub 只读接入
│   ├── knowledge-ingestion/spec.md         # 目录接入
│   ├── library-management/spec.md          # 知识库发布
│   ├── ocr/spec.md                         # 图片与扫描件识别
│   ├── reranking/spec.md                   # 候选重排
│   ├── resumable-investigation/spec.md     # 调查恢复
│   ├── retrieval/spec.md                   # 混合检索
│   └── workbench/spec.md                   # 调查工作台
└── changes/                                # 进行中的变更按名称分目录
    └── archive/                            # 已归档的变更
```

## 文档与许可

| 内容 | 入口 |
|---|---|
| 调查工作台、模拟演示与模型配置 | [工作台说明](docs/frontend.md) |
| 暂停、补充、重启恢复与运行数据清理 | [可恢复调查说明](docs/resumable-investigations.md) |
| 网页导入、目录导入、GitHub 和飞书接入、发布与回滚 | [网页资料管理](docs/web-library-import.md) · [试点资料负责人操作说明](docs/knowledge-ingestion-pilot-operations.md) |
| 团队账号、授权与审计 | [共享服务配置](docs/identity-access-audit-p0.md) |
| 受控版本、内网部署与整套恢复 | [知识库发布指南](docs/controlled-library-releases.md) · [内网试点指南](docs/managed-pilot-deployment.md) |
| 完整实验表格、统计方法与复现命令 | [评估文档](docs/evaluation.md) |
| 功能规格与需求变更 | [文档导航](docs/index.md) · [OpenSpec 流程](docs/development/openspec.md) |
| 技术选型、路线图与待验证清单 | [架构概览](docs/architecture/overview.md) · [路线图](docs/roadmap.md) · [历史验证](docs/architecture/verification.md) |
| 数据来源、下载方式与许可边界 | [数据说明](DATA_LICENSE.md) |

代码按 Apache-2.0 授权声明。语料、分块、向量、模型打分与生成文本不提交到仓库，也不适用代码许可证。TiDB 文档采用 CC BY-SA 3.0；CRUD-RAG 的许可审计结果和使用边界见[数据说明](DATA_LICENSE.md)。
