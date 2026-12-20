# 早期目录快照、成本假设与范围

> 从[架构验证记录](../architecture-decision.md)拆出，保留原节号和当时的判断。版本、报价和进度仅适用于原记录。当前行为见[规格导航](../index.md)，后续工作见[路线图](../roadmap.md)。

## 8. 仓库结构

```
zhrag/
├── .github/workflows/
│   └── ci.yml                      # Python 双系统 + 前端构建/单测/浏览器回归
├── README.md                       # 工作台入口、架构概览、认证结果与快速开始
├── DATA_LICENSE.md                 # 两个上游 + pinned commit 26f202bc + CC BY-SA 3.0 URI + CRUD-RAG 引用
├── pyproject.toml
├── src/zhrag/
│   ├── io_utils.py                 # ✅ 已建成（UTF-8 端口）
│   ├── tokens.py                   # ✅ 已建成（中英双分量估算）
│   ├── answering.py                # ✅ 单轮证据问答与引用校验
│   ├── agent.py                    # ✅ 受限文档调查、工具白名单与预算
│   ├── agent_planning.py           # ✅ 可选需求规划与覆盖门禁
│   ├── agent_answer_review.py      # ✅ 可选答案复核合同
│   ├── lexical/
│   │   ├── analyzers.py            # ✅ char_ngram / jieba_words / union
│   │   ├── bm25.py                 # ✅ Okapi BM25，可插拔 analyzer
│   │   └── sparse.py               # ✅ BM25 权重 -> 稀疏向量
│   ├── chunking/
│   │   └── markdown.py             # ✅ 两阶段 header-aware
│   ├── retrieval/
│   │   ├── fusion.py               # ✅ RRF（可加权、可指定融合深度）
│   │   ├── online.py               # ✅ 在线检索编排
│   │   └── adapters.py             # ✅ provider 与在线 Protocol 的接缝
│   ├── store/
│   │   ├── base.py                 # ✅ VectorStore / ChunkRecord Protocol
│   │   ├── milvus.py               # ✅ Lite / Standalone / Zilliz 适配器
│   │   └── tidb.py                 # ✅ 离线 TiDB Vector/HNSW + sparse postings 适配器
│   ├── providers/
│   │   ├── http.py                 # ✅ One Hub JSON transport：UA / 长退避 / Retry-After
│   │   ├── embedding.py            # ✅ embedding prompt / 批缓存 / provenance sidecar
│   │   ├── rerank.py               # ✅ Qwen3 rerank 请求与严格响应校验
│   │   ├── chat.py                 # ✅ LLM chat completion 与严格响应校验
│   │   ├── answering.py            # ✅ 在线生成、重试与配置指纹
│   │   ├── direct.py               # ✅ 直连传输，不自动重定向
│   │   ├── streaming.py            # ✅ 可选供应商 SSE 与完整性校验
│   │   ├── model_identity.py       # ✅ 仅忽略 ASCII 大小写的模型身份合同
│   │   └── cache.py                # ✅ gitignored 配对分数缓存 + provenance sidecar
│   ├── eval/
│   │   ├── metrics.py              # ✅ R@k / MRR / nDCG / ALL-gold / bootstrap
│   │   ├── agent_review.py         # ✅ 既有离线审核与证据校验
│   │   ├── agent_comparison.py     # ✅ 调查与基线的配对比较合同
│   │   ├── retrieval.py            # ✅ BM25/dense run 与共享逐查询指标
│   │   ├── rerank.py               # ✅ 窗口语义 / 指纹 / 配对检验族
│   │   ├── tidb_quality.py         # ✅ pair-aware TiDB 指标 / CI / bootstrap-Holm / 分层
│   │   ├── metrics_gen.py          # ✅ provider-free 生成指标合同与 lazy BERTScore
│   │   ├── quest_eval.py           # ✅ provider-free RAGQuestEval 与显式 denominator
│   │   ├── hybrid_mrl1024.py       # ✅ H 的离线 MRL 评估
│   │   ├── tidb_chunk_sweep_evaluation.py # ✅ M7 离线 chunk sweep
│   │   └── tidb_bad_cases.py       # ✅ M11 aggregate-only retrieval attribution
│   ├── service/
│   │   ├── app.py                  # ✅ FastAPI
│   │   ├── agent_stream.py         # ✅ 请求级 SSE 进度、队列与合作取消
│   │   ├── observability.py        # ✅ provider-free 脱敏 trace contract
│   │   └── static/index.html       # ✅ 单文件静态前端 + 阶段耗时条
│   └── ingest.py                   # ✅ 幂等：path 稳定键、sha256 变更检测、文档级 delta
├── frontend/
│   ├── src/App.tsx                 # ✅ React 调查工作台与模型选择
│   ├── src/lib/demo.ts             # ✅ 原创合成演示，无 API 调用
│   ├── src/glacier.css             # ✅ 冰川流线与浅深主题
│   ├── e2e/                       # ✅ 合成场景与接口的浏览器回归
│   └── package.json               # ✅ 构建、开发与独立生产预览命令
├── docs/
│   ├── evidence/
│   │   └── crud_rag_table8_v3.json # ✅ 仅含 Table 8 aggregate-only 历史证据
│   ├── evaluation.md               # ✅ 详细评估与证据边界
│   ├── agent.md                    # ✅ 调查接口与离线运行合同
│   ├── agent-iteration.md          # ✅ Agent 迭代与历史决策
│   ├── frontend.md                 # ✅ 前端架构与接口
│   ├── frontend-next-session.md    # ✅ 当前交接与后续顺序
│   ├── workbench-demo.md           # ✅ 生产预览与手动演示指南
│   └── branch-sync-handoff.md      # ✅ 旧工作树审查依据
├── scripts/                        # 评测、构建、服务与文档同步脚本
│   ├── corpus_stats.py             # ✅
│   ├── compare_dense_bm25.py       # ✅ dense/BM25/RRF 与 arity 分层
│   ├── evaluate_rerank.py          # ✅ top-100 断点评分 + top-50/100 离线分析
│   ├── evaluate_tidb_retrieval.py  # ✅ 冻结 runs/qrels 的 pair-aware 离线质量报告
│   ├── build_index.py              # ✅ manifest → chunk → index 发布
│   ├── bench.py                    # ✅ p50/p95/p99 + QPS
│   ├── review_agent.py             # ✅ 既有离线审核入口
│   ├── compare_agent.py            # ✅ 基线与调查对照运行
│   ├── sync_m9a_docs.py            # ✅ aggregate-only 证据与生成指标合同同步
│   ├── run_crud_generation.py      # ✅ M9b1 known-context 生成/QG/QA/semantic 编排
│   ├── sync_m9b_docs.py            # ✅ M9b1 合同状态与路线图同步
│   ├── evaluate_tidb_bad_cases.py  # ✅ M11 离线 aggregate-only 归因
│   ├── verify_tidb_store.py         # ⏳ opt-in TiDB Cloud synthetic smoke
│   └── sync_quality_gate_docs.py   # ✅ 独立 JUnit 质量门禁同步
├── tests/                          # ✅ provider-free、离线评测与集成回归测试
```

**语料目录（`crud-rag-subset/`、`tidb-rag-curated/`）保持在 `.gitignore` 里，一个字节都不提交。**

---

## 9. 成本预估

以下保留初版规划的**历史预算假设**，不是当前报价、实付账单或下一次运行预算。
旧 embedding 单价、QG/QA 数量和“四个生成任务”均未按当前 One Hub 账户重新认证；
现行 M9b 实现仅支持 `questanswer_1doc` 与 `event_summary` 两个任务，具体运行规模由计划决定。
新的运行应以实际 dry-run 缺口、缓存、配置和供应商价格重新估算，不能引用本表总计批准费用。

| 项目 | 用量 | 单价 | 成本 |
|---|---|---|---|
| Embedding 全量一遍（两个语料） | 4.88M tokens | ¥0.28/M | **¥1.37**（≈ $0.19） |
| ~~Embedding × 15 遍（MRL 消融 + 重建）~~ | ~~73M tokens~~ | — | **¥0**（实测 `dimensions` 即前缀切片，全部维度档共用一次嵌入，见 [§13](verification.md)） |
| Rerank top-100 已完成 sweep | 2,394 queries × 100 docs = 239,400 pairs | One Hub 实际价格未核实 | **不写金额**；不能套用 SiliconFlow 价格 |
| top-50 深度消融 | 复用上述前 50 个配对分数 | — | **¥0 额外调用** |
| 4B vs 8B | 当前 relay 无 4B | — | **取消** |
| RAGQuestEval — QG（M9b，本地 ignored artifact） | ~2,400 题 × ~800 tok | 按 LLM 计费 | **≈ ¥30**（⚠️ 估算，不提交） |
| RAGQuestEval — QA（M9b，中档判官，本地 ignored artifact） | ~2,400 × N 题 × ~600 tok | 按 LLM 计费 | **≈ ¥20 / 配置**（⚠️ 估算，不提交） |
| 生成侧 LLM 输出（4 个任务 × ~2,000 行 × ~250 tok） | ~2M tokens 输出 | 按 LLM 计费 | **≈ ¥40**（⚠️ 估算） |
| BERTScore / BLEU / ROUGE | 本地 CPU | — | **¥0** |
| Milvus Lite / Standalone (WSL2) | 本地 | — | **¥0** |
| Zilliz Cloud Free | 5 GB / 2.5M vCU/月 | 免费 | **¥0** |
| GitHub Actions（公开仓库） | — | 免费 | **¥0** |
| M11 脱敏 trace contract + 离线归因 | 本地、provider-free | — | **¥0** |
| **总计（含全部消融，保守）** | | | **≈ ¥200–250（约 $28–35）** |

存储侧：1,832 TiDB chunks @ 4096 维 float32 ≈ **30.0 MB**；MRL-1024 ≈ **7.5 MB**；全部落在 Zilliz Free 的 5 GB 里，**约 175 倍余量**。

**成本与数据边界三条铁律**：① 重排分数按 `(qid, docid)` 缓存并由 sidecar 绑定 model/input provenance，
但它们是语料派生物，**只留 gitignored 本地目录、绝不提交**；② QG/QA/生成文本、`quest_gt` 与
对应 cache 同样只留 gitignored 本地目录，不因 M9b 完成而改变许可边界；③ CI 只跑无需 API key、
无需派生缓存的单元测试，付费指标只允许手动触发并断点续跑。

---

## 10. 明确不做的事

| 不做 | 一句话理由 |
|---|---|
| **不用 LangChain / LlamaIndex 做地基** | 当前固定检索流程使用窄 Protocol 即可表达，优先减少运行时依赖和评估中的隐式行为 |
| **不上 DSPy** | prompt optimizer 是消融矩阵里的**不受控混杂因素**：分高的配置可能只是被优化得更狠。要用就单独放到生成阶段实验、检索侧冻结 |
| **不上 GraphRAG / Self-RAG / CRAG** | 每一个都能单独吃掉 5 周，而且和「检索评估」这条主线正交。README 提一句「已知但本项目未覆盖，见 Roadmap」即可 |
| **不做微调（embedding / reranker / LLM）** | 需要标注数据与 GPU 时长，且会让「我的评估集有效吗」这条主线被稀释 |
| **不用 pgvector** | 索引维度 4096 > halfvec 上限 4000，物理上做不到原生索引。写成 `docs/why-not-pgvector.md` 反而是加分项 |
| **不把 TiDB 做主存储** | Vector Search 仍是 public preview，HNSW 依赖 TiFlash；Full-Text Search 仍 early-stage/region-gated 且 tokenizer 语义不同；TiDB adapter 只有离线合同，live smoke 尚未完成 |
| **不用 Qdrant Cloud 免费层挂公网链接** | 在本次验证范围内**没有找到一手官方页面支持“闲置 1 周挂起、4 周删除”这一精确说法**，因此不把它写成事实。若使用 Qdrant Cloud，部署前必须按当前计划条款核对；否则使用可重建的 Milvus/Zilliz 或自托管方案 |
| **不用 RAGAS 做主力评估框架** | 2026-02-24 起无提交、559 open issues，而 deepeval/langfuse/opik/phoenix 当天都在发版；且 `adapt()` 默认 `adapt_instruction=False`，中文提示词是半英半中 |
| **不开数据库内置中文分词器** | Milvus `chinese` analyzer = jieba `cut_for_search` = 你实测最差的 73.4%，比 char bigram 低 2.5 分 |
| **不提交任何语料字节（含「小样本」）** | CRUD_RAG **根本没有 LICENSE 文件**（Apache badge 只是 README 里的 shields.io 图片，GitHub API 报 `license: None`），8 万篇新闻无出处无授权声明；TiDB 文档是 CC BY-SA 3.0，你的 chunk 输出属于 Adaptation |
| **不用 Docker（本阶段）** | 本机没装；Milvus Lite 纯 Python；M11 只交付 provider-free trace contract 与离线归因，不把 Phoenix UI 作为已验证依赖。真需要 Standalone 时进 WSL2 |
| **不做多租户 / RBAC / 审计** | 没有任何编排框架白送这些，它们来自数据库和应用层；且 Dify 的许可证明确禁止未授权的多租户运营 |
| **不做原生移动应用、通用工作流编辑器或通用聊天记忆** | 已交付响应式 React 工作台；2026-10-28 将边界扩展为同一调查的持久暂停、补充与恢复，仍不引入可编辑编排或跨调查聊天记忆 |

---
