# 技术栈与向量数据库选型

> 从[架构验证记录](../architecture-decision.md)拆出，保留原节号和当时的判断。版本、报价和进度仅适用于原记录。当前行为见[规格导航](../index.md)，后续工作见[路线图](../roadmap.md)。

## 2. 技术栈选型表

| 层次 | 选型 | 理由 | 备选（及改选条件） |
|---|---|---|---|
| **向量数据库** | **Milvus**：本地 `milvus-lite 3.2.0`（纯 Python，支持 Windows）→ WSL2 Ubuntu-24.04 Standalone → Zilliz Cloud Free（5 GB / 5 collections / $0） | 4096 维无压力（上限 32,768）；`hybrid_search` + `RRFRanker` 服务端融合；collection alias 支持原子换索引；同一份 pymilvus 代码跑三种部署 | **Qdrant v1.19.0**（原生 `qdrant-x86_64-pc-windows-msvc.zip`，无需 Docker/WSL2）。改选条件：你决定公网 demo 自己托管 VPS / HF Space，或彻底拒绝 Docker。**pgvector 已被排除**，见 §3 |
| **检索框架** | **自研薄层**：窄 Protocol、frozen settings 与显式组合根 | 当前检索步骤固定，依赖注入足以隔离编码器、存储和重排器，便于单独测试 | 只有出现真实的编排需求时才引入框架；新增适配层需验证是否改变检索或评估合同 |
| **embedding** | **Qwen/Qwen3-Embedding-8B** @ One Hub relay；本地保留 4096 维缓存，部署候选为 MRL 1024 维 | 已实测 4096→1024 的 R@1 仅 −0.50pp、Holm p=0.684，存储降 75%；中转站行为与 SiliconFlow 不能混用 | Qwen3-Embedding-4B。改选条件：有可用 endpoint 后，在相同语料与 query 上做配对检验，而不是引用 C-MTEB 的跨模型点估计 |
| **rerank** | **Qwen/Qwen3-Reranker-8B** @ One Hub relay，传 `instruction`，部署窗口候选 **top-50** | 已在冻结的 dense-4096 hybrid 上完成 top-50/100 分层消融：arity=1 `hit@1` +6.06pp（Holm p=0.0003），arity=3 `ALL@10` +7.15pp（p=1.32e−09）；top-100 未显著优于 top-50 | 4B 对照取消：当前中转站不提供。若换 provider，必须新建独立 fingerprint/cache，不能与现有 8B 分数混用 |
| **LLM（生成）** | 由 `LLM_*` 配置注入 OpenAI-compatible chat；调查可用 `--agent-model` 提供服务端白名单，本机已验证 DeepSeek / GLM 各一次完整调查 | 每次请求固定模型、不自动回退；模型身份仅忽略 ASCII 大小写，版本与命名空间仍严格区分；结构、引用及传输完整性持续校验 | 单次链路与引用核验不证明模型质量或稳定性；生成与调查均需显式启用，延迟不能引用检索基准代替 |
| **LLM（评判）** | 当前 TiDB pooled qrels：与 QG 相同的 `gpt-5.6-sol`、`reasoning_effort=high`；未来生成侧对比实验仍要求独立 judge | 本轮可用配置只有同一请求模型，因此报告明确写 **self-agreement / synthetic labels**，不冒充独立复核；若要提升标签可信度，应在冻结 pool 上补不同模型复判或人工校准 | DeepSeek-V3 类或 Kimi 等非生成模型；切换后必须新建 provenance/cache，不与现有判断混用 |
| **分块** | 已建成的两阶段：header split → 掩码 code fence/table → target=400 合并小块/拆大块 | 实测 n=1,832，p50 371，p90 734，欠长块 5.0%，代码块破损 0；M7 已完成 256/400/800 source-level known-item sweep | 400 保留为 canonical reference；M7 两个相对 400 的主终点比较经 Holm 均未显著，不能声称 400 全局最优、等价或无损 |
| **检索管线** | dense-4096（COSINE）+ sparse（char-bigram BM25，**IP**）两臂检索 → 客户端 exact RRF → 客户端 Qwen3-Reranker-8B 重排 top-50（请求窗口 top-100） | 三段式，每段可单独消融；top-50 由 top-100 未检出额外收益的实测决定 | `compare_dense_bm25.py` 实测的是**客户端加权 RRF**：0.3/0.7 相对 dense 单臂 16 胜 4 负，Holm p=0.047；不能作为 Milvus `WeightedRanker` 分数融合的实测证据。后者若比较，须独立冻结配置和运行；客户端 RRF 的 k 对照也不能直接归于服务端 `RRFRanker` |
| **词法检索** | **客户端算 char-bigram BM25 权重，作为 SPARSE_FLOAT_VECTOR 推给 DB** | `run_lexical_sweep.py` 的客户端词法实验中，jieba 搜索模式 R@1 73.4%，char bigram 75.9%；属于描述性比较。数据库内置 `chinese` 使用 jieba 搜索模式及过滤器是实现配置依据，并非数据库端到端质量实测 | 保持客户端 BM25 可复现合同，避免数据库分词、过滤器与 IDF 范围同时改变；服务端 analyzer 的质量需另做对照 |
| **服务层** | FastAPI + 同步 provider；新增 SQLite 持久调查、检查点与独立 SSE 订阅，旧请求级接口兼容 | 多模型共享检索器及 admission；有序事件、命令幂等、租约代次保护执行边界，进度观察不进入模型输入 | 合作式暂停/取消；恢复仅覆盖已保存边界，调用结果未知时终止恢复，不承诺外部 exactly-once 或即时停止计费 |
| **前端** | React + TypeScript + Vite；React Flow 流程图、Radix 交互组件与 Motion 动效；构建后由 FastAPI 挂载 `/workbench/`，原 `/` 静态页保留 | 用户选择 React 后，以逐次调用、证据阅读和异常终态支撑调查检查；默认原创合成演示可独立生产预览，无需后端与密钥 | 保持现有冰川流线和模型入口，不扩展为通用工作流编辑器；持久会话、跨会话历史和公网部署另行设计 |
| **评估** | 检索侧：**已建成**（R@k / MRR / nDCG / ALL-gold / bootstrap CI / paired bootstrap）。生成侧：**M9a 已冻结独立指标合同**（逐样本 BLEU/ROUGE-L、可选真实 BERTScore、RAGQuestEval 评分语义），真实生成实验留给 M9b | 不安装或移植无授权的 CRUD_RAG 代码；Table 8 只保留 aggregate-only 来源证据 | RAGAS 只作为「我知道这个框架」的一行说明。**不要当主力**：最后一次 commit 2026-02-24，559 open issues，而竞品当天都在发版 |
| **可观测性** | **provider-free retrieval trace contract**：默认 no-op sink，测试用 in-memory sink；可选 sink 只接收脱敏 span lifecycle、profile fingerprint、候选/输出计数与八阶段耗时 | 不把 Phoenix/OTEL 运行时或外部 UI 当作已验证交付；HTTP 检索 trace 不覆盖生成，生成状态固定为 `not_evaluated` | Phoenix / OpenTelemetry 可作为后续 exporter，但必须单独验证部署、许可与数据边界 |
| **工程化/CI** | Python：GitHub Actions ubuntu + windows 双 leg（**故意不设 PYTHONUTF8/PYTHONIOENCODING**），ruff + mypy + pytest；前端：独立 ubuntu job，Prettier、Vitest、TypeScript/Vite 构建与 Playwright Chromium | 双系统 Python 验证不同默认编码；前端浏览器回归使用原创合成场景和拦截的 API，不调用真实模型 | 本地 Chrome 验证与 CI Chromium 分别记录，不把本地通过写成远端 CI 已通过 |

---

## 3. 向量数据库为什么选它（正面回答）

### 3.1 pgvector：**直接出局，且理由反直觉**

pgvector 0.8.6（2026-07-29）的索引维度上限至今是：`vector` **2,000**、`halfvec` **4,000**、`bit` 64,000、`sparsevec` 1,000 非零元。**4096 > 4000**——网上人人复述的「维度超了就转 halfvec」这条建议，恰好在 Qwen3-Embedding-8B 的宽度上**差 96 维失效**。`vector` 类型本身能存 16,000 维，但**存得下不等于索引得了**。

pgvector README 的 FAQ 只给三条出路：half-precision（≤4000，还是不够）、binary quantization（`bit`，召回大幅损失）、切子向量/降维。也就是说，走 Postgres 只能放弃原生 4096。

数据库维度限制应以对应版本的官方文档核验，并区分可存储维度与可索引维度。

### 3.2 Top-3 正面对比

| 维度 | Milvus | Qdrant | TiDB Vector |
|---|---|---|---|
| **4096 维原生支持** | ✅ 上限 32,768 | ✅ 上限 65,535 | ✅ 上限 16,383 |
| **混合检索** | ✅ 服务端 `hybrid_search([AnnSearchRequest...], ranker=RRFRanker())`，Lite 本地也支持 | ✅ `prefetch` + `rrf`/`dbsf`（v1.10+），RRF 的 k 可调（v1.16+），加权 RRF（v1.17+）——融合 API 比 Milvus 更干净 | SQL 暴露 vector/full-text 两臂；本仓库为保持 frozen exact RRF 语义在客户端融合。`pytidb` 不是 runtime 依赖 |
| **中文全文检索** | ✅ 内置 `chinese` analyzer = jieba + cnalphanumonly；另有独立 `jieba`/ICU/Lindera tokenizer。**但你不该用**（见下） | ❌ 无 jieba，只有 `multilingual` tokenizer + BM25-as-sparse-vector + `idf` modifier | ⚠️ `WITH PARSER MULTILINGUAL` 支持中日韩；当前仍称 early stages，限 TiDB Cloud Starter 的 Oregon / N. Virginia / Tokyo / Frankfurt / Singapore。它不等于本项目实测的 char-bigram arm |
| **元数据过滤** | ✅ 完整 Milvus 表达式：`text_match()`、JSON path、`array_contains`、`$meta[...]` | ✅ payload filter，每个 prefetch 可独立带 filter | ✅ 就是 SQL WHERE（这点最强） |
| **Windows / WSL2** | ✅ Lite 3.2.0 是纯 Python `py3-none-any` wheel，官方 Requirements 明写 Windows；faiss-cpu 1.15.0 有 cp313 win_amd64 wheel。⚠️ **Windows+3.13 组合不在上游 CI 矩阵内** | ✅✅ 官方发布 `qdrant-x86_64-pc-windows-msvc.zip`，解压即跑，**安装路径最干净** | ☁️ 纯云，本地无关 |
| **免费额度长期存活** | ✅ Zilliz Cloud Free：5 GB / 2.5M vCU/月 / 5 collections。官方页面**没有写 Free 集群闲置 N 天自动删除/挂起**；但 Terms 保留服务终止权，且终止后不承诺保留数据。不能承诺永久存活，必须保留可重建 artifact | ⚠️ 原生 Windows 运行路径干净；免费云集群的闲置/删除策略必须按当前官方条款自行核对，不能把未经一手来源确认的“1 周挂起、4 周删除”写成定论 | ⚠️ Starter：5 GiB 行存 + 5 GiB 列存 + 50M RU/月，免信用卡。配额耗尽会影响新请求，长期闲置/归档条款仍需单独核对 |

### 3.3 关键设计决策：**不要用数据库的中文分词器**

Milvus 内置 `chinese` analyzer 的配置为 `{"tokenizer": "jieba", "filter": ["cnalphanumonly"]}`，简写 `{"tokenizer": "jieba"}` 默认 `mode="search"`。本项目 `run_lexical_sweep.py` 比较的是客户端 jieba `cut_for_search` 与 char bigram：R@1 点估计分别为 **73.4%** 与 **75.9%**，未做配对显著性检验。数据库的过滤器、BM25 实现和 IDF 统计范围并未包含在该实验中，不能据此声称实测数据库开关会降低质量。

正确做法：进程内算 char-bigram BM25 权重 → 作为 `SPARSE_FLOAT_VECTOR` 写入 → `SPARSE_INVERTED_INDEX` + `metric_type="IP"`。数据库负责两臂检索，默认在线路径在客户端执行 exact RRF。

三个副产品：
1. 绕开 Milvus Lite「BM25 IDF 按 segment 局部统计」的限制，否则 Lite 的分数与 Standalone/Zilliz 对不上，会**悄悄污染你上报的指标**；
2. 数据库选型变得基本可逆（委托两臂检索，默认融合仍在客户端）；
3. 选型依据：客户端词法实验支持选用 char bigram；将相同 BM25 权重写成稀疏向量，能保持已评测的词法合同。数据库内置 analyzer 的端到端质量仍待独立验证。

### 3.4 对「用 TiDB 向量检索服务 TiDB 文档」这个叙事的直接裁决

**做，但只做成 adapter 接口后面的第二后端，绝不做主存储。**

理由是当前一手文档与本项目验证状态都不支持它承重：
- 向量检索当前仍是 **public preview**（"might be changed without prior notice"）；
- HNSW 向量索引依赖 **TiFlash replica**，ANN 查询形状也有限制；
- 全文检索仍在 early stages，限 TiDB Cloud Starter 的五个 AWS region，且其 `MULTILINGUAL` parser / BM25 不是本项目实测的 char-bigram arm；
- 本项目的 frozen exact RRF 已在客户端实现；换用另一套融合会让“后端对照”同时改变算法；
- 仓库没有真实 TiDB endpoint，尚无 `EXPLAIN annIndex`、建索引、两臂排序、round-trip、publish/reconnect 证据。

把头条指标压在未经本项目 live smoke 的 preview 能力上，会使复现路径缺少完整的验证闭环。

**当前实现**：`VectorStore` Protocol 下保留 `MilvusStore` 主路径，并新增惰性 PyMySQL 的 `TiDBStore`：dense 使用原生 VECTOR/HNSW，char-bigram BM25 使用 companion sparse postings，exact RRF 仍在客户端。README 已写明「为什么 TiDB 的文档没有跑在 TiDB 上」；只有真实 TiDB Cloud 实例通过上述 smoke 后，才声称“双后端跑通”。

**这一节比那个噱头本身更有价值**——它证明你拿一手文档验证了厂商宣传并做了判断。可插拔后端接口本身就是整个项目最强的工程信号。

---
