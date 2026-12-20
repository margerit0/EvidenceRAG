# 架构决策索引与验证记录

当前实现见[系统架构](architecture/overview.md)，行为约束见[能力规格](index.md)，后续工作见[路线图](roadmap.md)。本页保留原节号和同步器维护的实验区。历史成本、排期与供应商信息只用于追溯。

## 按问题查找

| 原位置 | 专题 |
| --- | --- |
| 卷首 | [调查恢复与早期架构修订](architecture/history.md) |
| §2、§3 | [技术栈与向量数据库选型](architecture/technology.md) |
| §4 | [Qwen3 嵌入、重排与供应商调研](architecture/models.md) |
| §5、§6 | [语料分工](#corpora) · [评估方案与实验记录](#evaluation-design) |
| §7 | [历史里程碑与认证范围](#milestones) |
| §8、§9、§10 | [早期目录快照、成本假设与范围](architecture/planning.md) |
| §11 | [技术摘要与证据边界](#technical-summary) |
| §12 | [工程与实验问题记录](architecture/pitfalls.md) |
| §13 | [验证清单与历史待办](architecture/verification.md) · [自动生成的验收记录](#generated-checks) |

## 已采用的决策

- [ADR 001 · 客户端按排名融合](architecture/decisions/001-fusion.md)说明客户端 exact RRF 的复现边界。
- [ADR 002 · 按持久化边界恢复调查](architecture/decisions/002-recovery.md)说明检查点、租约与未知调用。
- [ADR 003 · 分离发布准备与生效](architecture/decisions/003-publication.md)说明并发切换与历史版本。
- [ADR 004 · 按资料类型选择识别路径](architecture/decisions/004-ocr.md)说明数据外发与任务恢复。

<a id="corpora"></a>

## 5. 两个语料怎么组织

**核心原则：CRUD-RAG 是尺子，TiDB 是产品。尺子上调参，产品上展示，两者数据永不混流。**

<!-- BEGIN TIDB-CORPUS-EVAL-STATUS -->
| | `crud-rag-subset`（5,681 篇干扰语料） | `tidb-rag-curated`（450 篇 / 450 篇入库 / 1,832 chunks） |
|---|---|---|
| **角色** | **探索性检索 benchmark**——现有消融数字来源 | **部署集 + 合成 pooled qrels**——公网 demo 与域内评测输入 |
| **有无 gold label** | 有上游 `evidence_document_id` | **无上游人工 gold**；已有 direct/paraphrase QG、四系统 pooling、rank-blinded LLM judge 形成的合成 qrels |
| **在它上面调什么** | 已探索 analyzer、fusion 权重、rerank 深度、MRL 维度 | 当前冻结配置，不用这批 query 反向调参；若要调，先拆 dev/test 或明确为探索性 |
| **在它上面测什么** | R@1 / MRR@10 / nDCG@10 / ALL-gold@10 + 配对检验 | 已完成 Hit@1 / R@1 / MRR@10 / binary+graded nDCG@10、source-cluster bootstrap、direct/paraphrase 与描述性词面重叠分层；HTTP 延迟/QPS 已由 M8 独立认证，增量重建仍待测 |

当前 TiDB qrels 覆盖 490 个 pair / 980 条 query / 24,525 个 pooled candidates，分属 245 个 `gold_source_key` 源聚类。
四条冻结 run 的 top-1/top-10 候选均已判断，但 **100% judged coverage 不是 100% retrieval quality**；质量表已用 source-clustered 95% CI、双尾配对 source-cluster bootstrap 与 Holm 校正生成。
<!-- END TIDB-CORPUS-EVAL-STATUS -->

### 怎么避免看起来像过拟合

1. **配置冻结点写死**：README 明确写「所有超参在 CRUD-RAG 5,681 文档评测集上选定，选定后冻结，原样部署到 TiDB 语料，未在 TiDB 上做任何调参」。这句话本身就是方法论声明。
2. **dev/test 边界必须按事实描述**：早期计划是 1doc(800) 做 dev、2docs+3docs 只最终上报，但后续 arity 分层、RRF 审计与 rerank 深度消融已经查看了全部 2,394 条。现有数字因此是**探索性 benchmark 结果，不是未触碰的 test 泛化估计**；发布前若要声称泛化，必须另建 held-out split 或外部语料，不能继续沿用这条已失效的计划。
3. **报告置信区间**：**消融表每一行带 95% CI，配置间差异带 p 值与 win/loss**。✅ `paired_bootstrap_test` 已于 2026-08-19 审计（详见[验证清单 §13](architecture/verification.md)）：配对重采样 query、单尾、Holm 已实现；另修了蒙特卡洛分辨率下界与 `observed<=0` 的保守短路，并为二元指标加了精确 McNemar。**一个带 CI 与 win/loss 的 +1.2pt 是工程结论；一个裸的 +1.2pt 是噪声** —— 本项目的 dense vs BM25 正是「裸看 +2.1pt 像结论、配对检验后是噪声」的实例。
4. **TiDB 侧按标签来源限定结论**：无标注量继续报告延迟、吞吐、chunk 分布、代码块完整率与增量重建计数；合成 pooled qrels 可用于域内系统指标，但必须显式标为合成标签，并与上游人工 gold 隔离。**不要把 judged coverage 写成质量，也不要把合成 qrels 写成人工标注。**
5. **两个语料及其派生物都不入库**：`.gitignore` 覆盖语料目录，向量、chunk、rerank pair score 与可能复述原文的 QG 输出同样不得提交；许可边界记录在 `DATA_LICENSE.md`。

---

<a id="evaluation-design"></a>

## 6. 评估方案

### 6.1 检索侧消融表骨架（主表）

**已实现**：`src/zhrag/eval/metrics.py` 里的 R@k / MRR@k / nDCG@k / ALL-gold@k / bootstrap_ci / paired_bootstrap_test / **mcnemar_exact** / **win_loss_tie** / **bootstrap_p_floor** / **holm_floor_flags** / holm_bonferroni，`src/zhrag/retrieval/fusion.py` 的 **RRF（可加权、可指定融合深度）**，以及 `eval/rerank.py` 的窗口语义、输入指纹与四个预声明检验族。以下只是把它们排成表。

**列**：

| 列 | 说明 |
|---|---|
| `config_id` | 与 YAML 文件名一一对应 |
| `corpus_size` | 500 / 2000 / 5681（**永远显式，绝不省略**） |
| `retriever` | bm25-bigram / bm25-jieba / dense-4096 / dense-1024 / hybrid-rrf |
| `chunk_target` | 256 / 400 / 800 |
| `rerank` | none / qwen3-8b@50 / qwen3-8b@100（当前 provider 无 4B） |
| `R@1` ±95%CI | **头条指标** |
| `MRR@10` ±95%CI | 头条指标 |
| `nDCG@10` ±95%CI | 头条指标 |
| `ALL-gold@10` | 按 1doc/2docs/3docs 分列（**3docs 的 68.9% 天花板必须同表标注**） |
| `p_vs_baseline` | 二元指标用**精确 McNemar**（多 gold 时测试 `hit@1` / `ALL@10`，不把分数型 R@1 塞进列联表），连续指标用**配对 bootstrap**；按预声明 family 做 Holm 校正 |
| `win/loss` | 逐查询胜/负计数。**必列** —— 同样是 +2pp，由 86 胜 69 负得来（churn 0.80，不可检测）和由 16 胜 4 负得来（显著）是两回事，而 delta 列一模一样 |
| `index_build_s` | jieba+bigram 并集慢 7 倍这件事要有列承载 |
| `latency_p95_ms` | 端到端 |
| `cost_usd` | 该配置跑一遍的 API 花费 |

**行（最小可交付的 12 行）**：

```
A. bm25-bigram          @5681, unit=document, chunk=N/A, rerank=none      ← 基线，已有 75.9 / 0.857
B. bm25-jieba-precise    @5681, unit=document, chunk=N/A, rerank=none      ← 已有 74.8
C. bm25-jieba-search     @5681, unit=document, chunk=N/A, rerank=none      ← 已有 73.4
D. dense-4096            @5681, unit=document, chunk=N/A, rerank=none      ← ✅ 已测 78.0 / 0.866
E. dense-1024 (MRL)      @5681, unit=document, chunk=N/A, rerank=none      ← ✅ 已测 77.5 / 0.861（p=0.684，不显著劣于 D）
F. dense-512  (MRL)      @5681, unit=document, chunk=N/A, rerank=none      ← ✅ 已测 78.4 / 0.864（p=0.684）
G. hybrid-rrf (A+D)      @5681, unit=document, chunk=N/A, rerank=none      ← ✅ 已测（离线）79.9 / 0.881；vs A +4.00pp（p=1.6e-03，显著）；vs D +1.87pp（Holm p=0.231，不显著）
G'. hybrid-rrf 加权 .3/.7 @5681, unit=document, chunk=N/A, rerank=none     ← ✅ 已测（离线）79.5 / 0.878；vs D +1.50pp（16 胜 4 负，Holm p=0.047，全表唯一显著优于 D）
H. hybrid-rrf (A+E)      @5681, unit=document, chunk=N/A, rerank=none      ← ✅ 已独立离线运行；结果见下方报告生成区
I. G + rerank-8b@50      @5681, unit=document, chunk=N/A                   ← ✅ 已测：按 arity 报告；当前部署候选
J. G + rerank-8b@100     @5681, unit=document, chunk=N/A                   ← ✅ 已测：未显著优于 I
K. ~~4B vs 8B~~                                             ← ❌ 取消：中转站没有 4B（见 §4.5）
L. H + rerank-8b@50      @5681, unit=document, chunk=N/A    ← 未运行；需基于 H 新冻结候选与重排缓存
M. bm25-bigram           @500,  unit=document, chunk=N/A, rerank=none      ← 饱和对照行，98.0 / 0.990
```

K 行的供应商限制见[模型调研 §4.5](architecture/models.md#45-provider价格限流)。
H baseline 已完成；L 是 CRUD 新闻的文档级重排实验，不能复用 G 的候选评分。
TiDB 的 256/400/800 分块 sweep 已独立完成，属于另一语料的 source-level、无重排实验。
若继续测试 TiDB 分块加重排，须另立语料范围、维度、候选深度与重排合同，不能混入 L 行。

<!-- BEGIN H-HYBRID-MRL1024-STATUS -->
H（A+dense-1024）已独立离线完成：1doc R@1 **79.6% [76.8%, 82.4%]**、MRR@10 **0.878 [0.860, 0.894]**；同次重建的 G R@1 **79.9% [77.0%, 82.6%]**。efficacy / binary 5/12 reject；efficacy / continuous 7/12 reject；retention / binary 1/6 reject；retention / continuous 1/6 reject。H−G 是双尾 difference test，不是 non-inferiority/equivalence；I/J 仍绑定 dense-4096 的 G 与原 rerank cache。
<!-- END H-HYBRID-MRL1024-STATUS -->

> **D/E/F 已于 2026-08-19 实测完成**（`scripts/probe_mrl_quality.py`，800 条 1doc 查询）。
> 三个结论改变了后续排期：
>
> 1. **dense 只比 BM25 高 2.1pp，且已证不显著**（78.0 vs 75.9；配对 95% CI [−0.88, +5.12]pp，
>    McNemar 精确双尾 p = 0.199）。头条指标不能靠 dense 单臂 —— 但**融合的理由反而更硬了**：
>    两臂 R@1 列联表 538 / 69 / 86 / 107，φ = 0.455，**并集 oracle 上限 86.6%**。G 行已把其中
>    4.00pp 兑现（对 A 显著）；I/J 已在 G 上完成；H 已作为独立 1024 维实验运行，结果由上方
>    `H-HYBRID-MRL1024-STATUS` 报告区生成。
> 2. **M6（MRL 消融）实际已经做完**，且零 API 成本：1024 维 −0.50pp（p=0.684）、128 维 −1.00pp
>    （p=0.521）、**只有 64 维显著劣化**（−4.25pp，Holm p=0.001†；† 表示 0/10,000
>    零分布样本达到观测值的 add-one 蒙特卡洛地板，不是 `<` 上界）。存储 93.1 MB → 23.3 MB（−75%）。
> 3. 因此 **E 而非 D 被用于独立 H 行的 dense 臂**：存储少 75%，H 的实际质量与配对检验由上方
>    认证报告区生成。但已完成的 I/J 付费实验明确建立在 G（dense-4096）上；不能事后把它们改名成 H。

**M 行必须存在，且和 A 行贴在一起。** 这是全篇最重要的排版决策——非技术筛选人看到孤零零的 75.9% 会当成退化。

### 6.2 中文生成指标与 CRUD-RAG Table 8 证据

<!-- BEGIN M9A-GENERATION-METRICS -->
**M9a：独立生成指标合同 + Table 8 证据（无付费调用）**

M9a 只交付纯内存评分、合成测试、来源证据和默认 CI 隔离；不读取 CRUD-RAG/TiDB 语料，不生成答案，不提交 `quest_gt`，不调用 QG/QA/chat/embedding/rerank/judge/Milvus。真实 event summarization 与 QA-1doc 生成实验留给 M9b。

**固定合同**：
- `mean_sentence_bleu4`：单 reference、token-level modified 1–4 gram precision、
  几何均值与标准 brevity penalty；无 smoothing、无 effective-order，逐样本后取算术平均。
- `crud_mean_sentence_bleu4_no_bp`：同一逐样本算法但移除 brevity penalty，只作兼容审计列，
  不称为 standard BLEU；两者都不是 corpus BLEU。
- `mean_sentence_rouge_l_f1`：token LCS 的 sentence-level precision/recall/F1（beta=1），
  逐样本后取算术平均；是 rougeL，不是 rougeLsum。
- `bert-base-chinese` 的真实 BERTScore 为可选模型适配器：lang=`zh`、layer=8、rescale_with_baseline=True、idf=False、batch=64、use_fast_tokenizer=False。
- `zhrag-rag-quest-eval-v1`：无法回答哨兵为 `无法推断`；报告论文全问题分母与历史代码条件分母，不把空条件集合伪造为 0。

Table 8 只作为历史来源锚点：历史值来自 [arXiv 2401.17043v3](https://arxiv.org/pdf/2401.17043v3) 的 Table 8（HTML 锚点：[https://ar5iv.labs.arxiv.org/html/2401.17043#S4.T8](https://ar5iv.labs.arxiv.org/html/2401.17043#S4.T8)，PDF 第 26 页；副本 SHA-256 `2e4ae0cb708fdca9d96bcf8d1c0713dae121195a0a31b78e3132e9ef4fa7db8a`）。 上游固定为 `https://github.com/IAAR-Shanghai/CRUD_RAG@1aace383994e1f68efa12cf2a8e2dadfb4102ceb`，许可状态仍为无 LICENSE；其聚合值不构成本项目数值等价或实现复用许可。
<!-- END M9A-GENERATION-METRICS -->
<!-- BEGIN M9B-GENERATION-STATUS -->
**M9b1：CRUD-RAG 生成评测编排合同**

M9b1 冻结合同 `m9b1-known-context-v1`，当前 profile 是 known-context：生成请求直接使用每条 case 的已知 context，暂不包含 retrieval stage。支持的 task 为 `event_summary`, `questanswer_1doc`。这不是 CRUD-RAG Table 8 reproduction，也不产生端到端检索质量结论。

**已交付的离线边界**：
- 输入、prompt、hash、cache row、question/reference bank 与 finalizer 均为纯内存合同；输入 schema=`zhrag-crud-generation-v1`，cache row schema=`zhrag-crud-generation-cache-row-v1`。
- generation、QG、reference QA、prediction QA 和 semantic stage 按依赖图断点续跑；每 case 最多 8 个问题，prompt estimator 超过 30,000 个估算 token 即拒绝截断。
- status/dry-run 是只读检查，不读取 `.env`，不导入 provider 或可选模型，不创建 cache、artifact directory 或 lock；付费 chat 与模型加载必须分别显式开启 guard。
- cache sidecar 重新认证 input manifest、prompt、model/endpoint、served model、父级 fingerprint 和完整性；final report 只能由完整、认证过的 cache 离线重建。
- 完成后的 provenance hardening 统一拒绝 Windows 路径别名与保留设备名，固定 artifact root 为项目内 `indexes/crud/generation/v1/`，拒绝运行/参考路径上的 symlink/junction，并要求 provider 显式返回且全程匹配 requested model；chat profile 域与公开 provenance envelope 已轮换到 v2，旧 v1 sidecar/samples/report 不会被新 runner 续跑、原地改写或发布。

**artifact 与隐私边界**：
- 文本型 cache、question/reference bank 和中间答案只允许存在于 `indexes/crud/generation/v1/` 的 gitignored 本地树；不提交 corpus、source、question、answer、prediction、embedding、provider payload 或 BERTScore 权重。
- 发布的 `numeric_samples.json` 与 `report.json` 只含匿名 sequence/cluster、task、metric、allowlisted fingerprint 和统计计数，不含任何原文或可回溯的 case/question identity。
- generation 指标按 case 统计，RAGQuestEval 按 question 统计，多问题 case 以 parent case 作 cluster；单 profile 只发布 descriptive cluster-bootstrap 95% CI，不做假设检验。

**RAGQuestEval 口径**：问题只从 exact ground-truth reference 生成；reference QA 与 prediction QA 分别使用 reference 和 evaluated prediction 作为 context，source article 不进入 QG 或任一 QA context。空的 conditional denominator 保持为 null/0，而不是伪造为零分。

**真实实验状态**：
尚无通过 `numeric_samples.json` 重算认证并同步到文档的 M9b2 真实结果；
本 marker 不发布任何真实生成、QG、QA、BERTScore 或 RAGQuestEval 数字。
真实实验继续受显式授权、append-only cache、固定 case 上限与 ignored-artifact 边界约束。

**入口**：
```bash
uv run python scripts/run_crud_generation.py --status
uv run python scripts/run_crud_generation.py --dry-run
# 付费 chat：显式加 --allow-paid-provider，并按 stage 的 prerequisite 顺序执行
# BERTScore：另需显式加 --allow-model-download；finalize 全程离线
```
<!-- END M9B-GENERATION-STATUS -->

### 6.3 LLM-judge 设计

- **区分两条 judge 链路**：当前 TiDB pooled qrels 的生成、验证与相关性判断都由已配置的 `gpt-5.6-sol` 完成，必须标为同模型 self-agreement 与合成标签；M9 的生成侧系统对比仍要求判官 ≠ 被评估生成模型（例如 Qwen 生成 → DeepSeek/Kimi 评判）。
- **RAGQuestEval 分成 M9a 与 M9b**：M9a 只对已经存在的答案 pair 做纯内存评分，固定 `无法推断` 的有限归一化、near-sentinel 分类、多重集 token overlap，以及论文全问题分母与历史代码条件分母；不生成问题、不提交 `quest_gt`。M9b 才负责付费 QG/QA 编排，所有 generated question/answer 与 `quest_gt` 只留 gitignored 本地 artifact。
- **无法回答的哨兵字符串是 `无法推断`**。先做 Unicode NFKC、空白、平衡外层引号和句末标点的有限归一化，再区分 exact/normalized/near；例如「根据材料无法推断具体日期」是 near、仍按可回答文本处理，并在报告中单独计数。
- README 里写明 judge 模型 + temperature + 日期。judge drift 会无声地作废跨轮次对比。

### 6.4 如果各臂打平怎么办

这是需要**提前决定**的分支，不能等测完再想：

1. **先看 CI 是否重叠**。✅ **这条已经用上了**：dense 单臂 vs BM25 的 95% CI 大幅重叠（+2.12pp，CI [−0.88, +5.12]pp），McNemar p = 0.199 —— 已如实报告「在本语料上 **dense 单臂**未带来统计显著提升」。这是第二个诚实的负结果，和 98.0%→75.9% 那个同样值钱。**注意它没有连坐 hybrid**：RRF 对 BM25 是 +4.00pp、p = 1.6e-03，显著。打平的是单臂，不是融合。
2. **切分难度桶再看。** ✅ **已于 2026-08-20 跑完**：按实际 gold 数而非任务名分成 809 / 802 / 783 条。结果不是笼统的「dense 随 arity 增大而全面领先」，而是**指标特异**：跨 arity 可比的 `hit@1` 上，dense vs BM25 为 +1.98pp / +0.37pp / +4.34pp，配对 95% CI 分别为 [−0.99,+4.94] / [−3.37,+4.36] / [+0.64,+8.17]pp，12 项二元 family 经 Holm 后 p=1.000 / 1.000 / 0.176，均不显著；`ALL-gold@10` 上，arity=2 为 **+6.48pp**（95% CI [+4.24, +8.73]pp，Holm p=2.81e-07），arity=3 为 **+15.71pp**（[+12.90, +18.52]pp，Holm p=1.66e-27）。**dense 强在把整套证据捞进 top-10，不强在把任一证据排第一。** 同时，1doc 上选出的 RRF k=10/depth=100 到 arity=3 的 ALL-gold@10 相对 dense **−5.11pp**（95% CI [−7.02, −3.19]pp，6 项 Holm p=1.67e-06），而 hit@1 −0.77pp（95% CI [−3.58,+2.04]pp，Holm p=1.000）不显著；所以退化不能泛化成「融合整体伤害多文档查询」，但一套融合配置通吃全部 arity 也不再受数据支持。复现：`scripts/compare_dense_bm25.py` section 5。
3. **换看 nDCG@10 和 MRR@10**。R@1 打平不代表排序质量打平。
4. **绝不通过换评测集来制造差异**。若换了，必须两个集都报。

---

<a id="milestones"></a>

## 7. 历史里程碑（业余时间，1 天 ≈ 3 小时有效工时）

本节保留原检索与评估路线图及各阶段认证口径。调查与工作台的[早期规划](architecture/history.md#早期调查与工作台规划)与[历史验收](architecture/verification.md)单独记录。其功能验证不改变既有 M8/M9 的性能与质量结论。当前待办见[路线图](roadmap.md)。

| # | 里程碑 | 天 | 交付物（artifact） | 数字（number） |
|---|---|---|---|---|
| **M0** | 仓库卫生 + CI | **1.0** | `.github/workflows/ci.yml`（ubuntu + windows 双 leg，windows 不设 PYTHONUTF8）；ruff 加 PLW1514；删除 `_research_*.py` / `_enc_test.txt`；`DATA_LICENSE.md` | CI 绿；ruff 0 error；测试通过率 100% |
| **M1** | 检索核心 Protocol 与显式组合根 | **1.5** | 现有 `retrieval/online.py`、`store/base.py`、`providers/*`、`lexical/*` 中的窄 Protocol，以及 `OnlineSettings` 和显式 adapter/组合根；没有已交付的 `registry.py`、`config.py` 或 `experiments/*.yaml` | BM25、dense、sparse、fusion、rerank 可注入并分别测试；配置语义由 frozen settings 约束 |
| **M2** | **Milvus store + provider 客户端 ✅ 2026-08-22** | **1.0** | ✅ `store/{base,milvus}.py`（vendor-neutral Protocol + 惰性导入的 pymilvus 适配器）；✅ `providers/{http,embedding,rerank,cache}.py`（One Hub/OpenAI-compatible transport、7 次长退避、严格响应校验、断点缓存与 provenance sidecar） | ✅ 适配器有 fake-client 契约测试（默认环境不 import pymilvus）；✅ 真实 Milvus Lite 集成通过 `scripts/verify_milvus_store.py`（schema 幂等、完整行 upsert、dense/sparse 两臂、fetch 定序、alias 切换、close 后重开）；`pymilvus==3.0.1` 收进可选 extra |
<!-- BEGIN M3-TIDB-EVAL-STATUS -->
| **M3** | **TiDB 全量索引 + 合成 pooled qrels + 离线质量 ✅ 2026-08-26** | **1.5** | ✅ `ingest.py` + `scripts/build_index.py` + `scripts/query_index.py`；✅ `scripts/build_tidb_{queries,pool,qrels}.py`；✅ `evaluate_tidb_retrieval.py` | 450 篇 evergreen → **1,832 chunks**；**490 pairs / 980 queries / 24,525 pooled candidates**。overall binary nDCG@10：BM25 0.701 / dense 0.793 / RRF 0.796 / rerank 0.914；以 245 个 source cluster 为重采样单位的 95% CI + 两个预声明 4-test 双尾 source-cluster bootstrap/Holm family。无上游人工 gold；本地 exact RRF 不代表服务端 hybrid_search |
<!-- END M3-TIDB-EVAL-STATUS -->
<!-- BEGIN H-HYBRID-MRL1024-M4 -->
| **M4** | 混合检索 + RRF | ~~1.0~~ **0.5** | 客户端 char-bigram → SPARSE_FLOAT_VECTOR（IP）；`hybrid_search` + RRFRanker | **离线部分已完成 2026-08-19，分层于 2026-08-20 补齐**（`scripts/compare_dense_bm25.py` + `retrieval/fusion.py`）：1doc hybrid **79.9 / 0.881** vs BM25 75.9（p=1.6e-03，显著）vs dense 78.0（Holm p=0.231，不显著）；多证据上 dense 的完整证据召回更强，而同一 RRF 在 arity=3 ALL@10 比 dense 低 5.11pp。在线链路已用客户端精确 RRF 落地（`retrieval/online.py`，两臂各 100 → 本地 RRF k=10/depth=100）；H（A+dense-1024）已独立离线运行：1doc R@1 **79.6% [76.8%, 82.4%]** / MRR@10 **0.878 [0.860, 0.894]**，同次重建的 G R@1 **79.9% [77.0%, 82.6%]**。H−G 只作双尾 difference test，I/J 仍绑定 G；M4 剩把融合搬进 Milvus 服务端并复现数字（服务端 tie 顺序与本地 doc-id tie-break 不保证一致，属优化路径而非默认精确路径） |
<!-- END H-HYBRID-MRL1024-M4 -->
| **M5** | **Rerank + 深度消融：离线部分 ✅ 2026-08-21** | **1.5** | ✅ `providers/rerank.py` + `providers/cache.py` + `eval/rerank.py` + `scripts/evaluate_rerank.py`；✅ 在线 stage 已接入 `retrieval/online.py`（**请求深度 100 / 应用深度 50** 分开建模） | 冻结 G（dense-4096 hybrid）统一评分 239,400 对：arity=1 `hit@1` +6.06pp（Holm p=0.0003），arity=3 `ALL@10` +7.15pp@50 / +7.41pp@100；arity=2 无显著增益；top-100 未显著胜 top-50。4B 对照因 provider 无模型而取消 |
| **M6** | ~~MRL 消融（原创）~~ **✅ 已完成 2026-08-19** | ~~1.0~~ **0.3** | `scripts/probe_mrl_quality.py`：4096→64 七档 + 逐维方差 + 配对检验 | 存储 93.1 MB → 23.3 MB（1024 维）；**1024 维 −0.50pp 不显著（p=0.684），仅 64 维显著劣化 −4.25pp（Holm p=0.001†；蒙特卡洛地板标记）** |
<!-- BEGIN M7-CHUNK-SWEEP -->
| **M7** | **TiDB chunk sweep（source-level known-item）✅** | **0.5** | 256/400/800；dense-4096 + char-bigram BM25 + exact RRF k=10；RRF 先于最终 arm 的 source collapse；不启用 rerank/chat | `tidb-chunk-t256-h384-v1` 2,802 chunks；origin-source MRR@10 0.870 [0.846, 0.893]<br>`tidb-chunk-t400-h600-v1` 1,832 chunks；origin-source MRR@10 0.862 [0.839, 0.884]<br>`tidb-chunk-t800-h1200-v1` 1,019 chunks；origin-source MRR@10 0.850 [0.824, 0.874]<br>主问题是 `400-origin exploratory known-item source retrieval sweep`，不是 passage-level answer relevance |
<!-- END M7-CHUNK-SWEEP -->
<!-- BEGIN M8-ROADMAP -->
| **M8** | **服务层 + HTTP 延迟/QPS ✅ 2026-08-28** | **1.5** | ✅ FastAPI + 单文件静态前端（阶段耗时条）+ `scripts/serve.py`；✅ `scripts/bench.py` + numeric-samples 认证 + `sync_m8_docs.py` | profile `tidb-docs-exact-rrf10-cached-query-no-rerank-v1`（cache-backed），正式请求 980/980 成功，HTTP p50/p95/p99 **197.4/228.3/244.4 ms**，**4.97 QPS**，并发 1；本机结果，不是生产 SLA，不与其他 profile 混写 |
<!-- END M8-ROADMAP -->
<!-- BEGIN M9B-GENERATION-ROADMAP -->
| **M9** | **生成侧评估（M9a ✅ / M9b1 编排合同 ✅；真实实验待授权）** | **2.0** | **M9a**：`eval/metrics_gen.py`、`eval/quest_eval.py`、合成测试、aggregate-only Table 8 evidence、独立文档同步；**M9b1**：纯内存合同、离线优先 CLI、QG/QA/生成 stage DAG（event_summary / questanswer_1doc）与 text-free finalizer | M9b1 已冻结 cache/provenance/privacy 合同；真实 provider 实验与结果数字不在本阶段发布 |
<!-- END M9B-GENERATION-ROADMAP -->
| **M10** | **TiDB 第二后端：离线合同已实现 / live smoke 待外部实例** | **1.0** | ✅ `store/tidb.py`：原生 VECTOR/HNSW dense、精确 sparse postings、alias registry 与合成合同测试；✅ README「为什么 TiDB 的文档没有跑在 TiDB 上」；⏳ TiDB Cloud schema/index、`EXPLAIN annIndex`、两臂排序、round-trip、publish/reconnect 真机验证 | 只有 live smoke 通过后才声称同一份 Protocol 双后端跑通 |
| **M11** | **检索可观测性 + Bad Case 归因 ✅ 2026-09-02** | **1.0** | ✅ 脱敏 trace start/end 合同与 FastAPI 生命周期接入；✅ 离线认证 frozen TiDB runs/qrels 并发布 aggregate-only `bad_case_report.json`；不依赖 provider/Phoenix/OTEL。运维 trace 只保留脱敏计数、耗时与 fingerprint，不含 query 或文档内容 | 按系统汇总 recall failure / ranking failure / success；该检索 trace 不覆盖生成，generation 固定 `not_evaluated` |
| **M12** | 公网部署待完成；README 工作台介绍已更新 | **1.0** | 待验证 Zilliz Cloud Free 集群与公网 demo；现有 README 提供本地合成演示入口 | 本地生产预览已验证，公网端到端访问仍待验证 |

> M11 已完成 provider-free retrieval/ranking 可观测性与离线 aggregate-only 归因；不声称 Phoenix/OTEL UI 或公网部署已验证。报告数字只从 gitignored `indexes/tidb/eval/bad_case_report.json` 读取，未经专用同步器认证不写入 README。generation=`not_evaluated` 仅限定该检索 trace；后续问答与调查接口的生成状态另行返回。

<!-- BEGIN M8-STATUS -->
> M8 在线 pipeline、FastAPI/静态前端与 HTTP benchmark 已完成。当前认证 headline 只绑定 `tidb-docs-exact-rrf10-cached-query-no-rerank-v1`：p95 **228.3 ms** / **4.97 QPS**；provider-included 与 cache-backed profile 必须分表，不能混成一个性能数字。
<!-- END M8-STATUS -->

<!-- BEGIN M8-RESUME-EVIDENCE -->
> M8 复现证据：`scripts/bench.py` 已对 cache-backed HTTP profile `tidb-docs-exact-rrf10-cached-query-no-rerank-v1` 完成 980 次正式请求；原始 numeric samples 与聚合报告均在 gitignored `indexes/tidb/eval/`，由 `sync_m8_docs.py` 校验 SHA-256 并离线重算。
<!-- END M8-RESUME-EVIDENCE -->

**合计 ≈ 15.5 天有效工时**。按每周 2 个工作日晚上 + 1 个周末日算，约 **5–6 周**。

**M0 优先完成**：可重复执行的测试、持续集成和数据许可说明是后续实验与发布的基础。

---

<a id="technical-summary"></a>

## 11. 技术摘要与证据边界

### 实现与实验摘要

**① 中文 RAG 评估框架与语料重建。** 发现 CRUD-RAG 官方 500 篇子集已饱和——40 行纯标准库字符 bigram BM25 即达 **R@1 98.0%、MRR@10 0.990**，任何检索配置均近满分、消融表无区分度；定位根因为语料规模不足与问句-证据表层重叠。从原始数据去重扩展至 **5,681 篇**干扰语料后 R@1 降至 **75.9%**、MRR@10 **0.857**，释放 **22 个百分点**可优化空间，并将主指标由已饱和的 R@5 改为 **R@1 / MRR@10 / nDCG@10**；全部指标附 95% bootstrap 置信区间，配置间比较对连续指标用**配对 bootstrap**、对二元指标用**精确 McNemar 检验**，全表经 **Holm-Bonferroni** 多重比较校正，并同时报逐查询**胜/负/平**计数。

**② 中文词法检索方案实测选型。** 客户端比较 jieba 精确模式（R@1 **74.8%**）、jieba 搜索模式（**73.4%**）与字符 bigram（**75.9%**）；jieba+bigram 并集在 1doc 上达 76.4% 但汇总的 ALL-gold@10 略低（85.3% vs 85.4%）、索引构建耗时 **3.1 倍**，最终选定字符 bigram。这些是描述性结果，未做配对显著性检验；数据库 analyzer 的配置检查不等于端到端质量实测。以客户端预计算 BM25 权重作为 SPARSE_FLOAT_VECTOR（`metric_type=IP`）写入，数据库承担两臂检索，当前在线路径在客户端执行 exact RRF。

**③ 面向技术文档的两阶段分块策略。** 完整 TiDB manifest 有 500 篇；`corpus_stats.py` 的以下统计排除 `temporal_releases`，对应 **450 篇**。纯标题切分导致 **63.5%** 分块 <100 tokens、最大块 **16,111** tokens；改为「标题切分 → 掩码代码块与表格 → 按 target=400 合并小块 / 拆分大块」，得 **1,832** 块，p50 **371** / p90 **734**，欠长块降至 **5.0%**，代码块破损 **0** 例；256/400/800 的质量对照见独立 M7 实验。

**④ 检索栈与成本/性能工程。** 基于 Qwen3-Embedding-8B 构建 dense + 字符 bigram BM25 双臂检索与 RRF 融合，在 5,681 篇语料 / 800 条单证据查询上 **R@1 由 BM25 基线 75.9% 提升至 79.9%（+4.00pp，65 胜 33 负，McNemar 精确检验 p = 1.6e-03）**；在全部 2,394 条查询上对冻结 hybrid 的 top-100 候选统一调用 Qwen3-Reranker-8B，离线消融显示 top-50 已使单证据 `hit@1` **+6.06pp**（95% CI [+3.34,+8.78]，Holm p=0.0003）、三证据 `ALL@10` **+7.15pp**（[+4.98,+9.32]，p=1.32e-09），而 top-100 无显著额外收益，因此部署候选选 top-50；<!-- BEGIN M8-RESUME-PERFORMANCE -->当前认证的 cache-backed HTTP profile `tidb-docs-exact-rrf10-cached-query-no-rerank-v1`（并发 1，不含 provider 墙钟）端到端 **p95 228.3 ms / 4.97 QPS**。<!-- END M8-RESUME-PERFORMANCE -->本项目记录 Qwen3-Embedding-8B 的 **MRL 降维质量曲线**：4096→1024 维存储由 **93.1 MB 降至 23.3 MB（−75%）**，R@1 **78.0%→77.5%（−0.50pp，配对 bootstrap p=0.684，Holm 校正后不显著）**；降至 128 维（−97% 存储）仍无显著损失，**64 维起显著劣化（−4.25pp，Holm p=0.001†；蒙特卡洛地板标记）**——官方技术报告未发布此数据。

**⑤ 用配对检验推翻自己的点估计，并据此改路线。** 8B 稠密检索相对 40 行纯标准库 BM25 名义领先 2.1pp，配对检验后判定**不显著**（95% CI **[−0.88, +5.12]pp**，McNemar 精确 p = **0.199**）；进一步用 R@1 列联表（both 538 / 仅 BM25 69 / 仅 dense 86 / 都不中 107，φ = 0.455，**并集 oracle 上限 86.6%**）判定两臂**互补而非冗余**，据此把主线从「换更强的单臂」改为「融合」，离线 RRF 兑现 **75.9% → 79.9%（p = 1.6e-03）**。同一批实验还显示**等权 RRF 相对 dense 单臂不显著（39 胜 24 负，Holm p=0.231），只有加权 0.3/0.7 显著（16 胜 4 负，p=0.047）**——赢在少破坏，不在多修好。

> ④ 中的 HTTP 性能句由 `M8-RESUME-PERFORMANCE` 区域从认证 numeric samples 生成；不要手写或跨 profile 混用。M4 的融合、M5 的离线 rerank 深度消融、M6 的 MRL、M8 的在线 pipeline/本机 HTTP benchmark，以及 M11 的 provider-free trace contract 与离线 retrieval attribution 均已完成；①②③⑤ 每一个数字也都已实测。M11 不包含生成阶段，generation 状态固定为 `not_evaluated`。
>
> ⚠️ **不要把「dense 打赢 BM25」写进任何一条要点。** 实测 +2.12pp、95% CI [−0.88, +5.12]pp、
> McNemar p = 0.199 —— **在本语料上不显著**。可以写的是融合后对 BM25 的 +4.00pp（显著），
> 以及「融合相对 dense 单臂的 +1.87pp 同样不显著（Holm p = 0.231）」。
>
> ⚠️ **不要把降维无损归因于 MRL 训练。** 实测跨文档逐维方差首尾比 1.047（平的），
> 没有信息前置聚集的证据。可写的是行为（掉多少 pp），不是机制。机制解释应作为待验证假设，而不是实测结论：
> 方差近似平坦不等于判别信息均匀；前缀截断也未被证明是随机投影。JL 界还依赖失真容限
> 与投影假设，不能只由文档数推出本实验的保距维数。


---

<a id="generated-checks"></a>

## 13. 自动生成的验收记录

其他历史核对项见[验证清单](architecture/verification.md)。

<!-- BEGIN H-HYBRID-MRL1024-CHECKLIST -->
- [x] **H：dense-1024 + char-bigram BM25 的独立等权 exact RRF 基线。** 已在 5,681 篇完整文档 / 2,394 条 query 上从同一 4096 维 cache 双侧前缀切片并重归一化，零 API、无 rerank；1doc nDCG@10 **0.908 [0.895, 0.921]**。H−G 两个 retention family 共 2/12 项通过 Holm；未拒绝项只写“未检测到差异”，不写“无损/等价”。复现：`scripts/evaluate_h_hybrid_mrl1024.py`。
<!-- END H-HYBRID-MRL1024-CHECKLIST -->
<!-- BEGIN M8-CHECKLIST -->
- [x] **M8：FastAPI 服务与 HTTP 性能基准。** `/api/search` 只编排现有 `OnlineRetriever`，有严格输入、脱敏错误、metadata allowlist、fail-fast 并发 admission 与单文件静态 UI；benchmark 排除 warm-up，报告 p50/p95/p99、成功 QPS、错误率/status 与八阶段耗时。当前认证 HTTP p95 **228.3 ms** / **4.97 QPS**。同步器从无文本 numeric samples 重算 aggregate；不调用 chat completion。
<!-- END M8-CHECKLIST -->
