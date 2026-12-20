# 本地产物与评估文档同步

语料、向量、缓存和报告均由 Git 忽略，新机器需按[评估与复现](../evaluation.md)重建。运行前先确认缓存是否齐全及哪些步骤会产生费用。

## 文档同步

[README](../../README.md) 的摘要由脚本生成，区块包括 `TIDB-EVAL-SUMMARY`、`ABLATION-SUMMARY`、`M8-README-HEADLINE` 和 `QUALITY-GATE-STATUS`。
详细结果写入 [evaluation.md](../evaluation.md)。所有同步器共用仓库根目录的 `.docs.lock`，`--repo-root` 指定锁所在目录。

以下脚本默认更新本文的对应区块。添加 `--check` 可检查所有目标文档是否同步，添加 `--local-artifacts` 可指定清单文件（兼容旧参数 `--claude-context`）。

| 同步脚本 | 本文区块 |
|---|---|
| [TiDB 评估](../../scripts/sync_tidb_eval_docs.py) | `TIDB-LOCAL-ARTIFACTS` |
| [混合检索](../../scripts/sync_h_hybrid_mrl1024_docs.py) | `H-HYBRID-MRL1024-ARTIFACT` |
| [HTTP 基准](../../scripts/sync_m8_docs.py) | `M8-LOCAL-ARTIFACTS` |
| [分块实验](../../scripts/sync_tidb_chunk_sweep_docs.py) | `M7-CHUNK-SWEEP` |

## 本地输入与派生产物

<!-- BEGIN TIDB-LOCAL-ARTIFACTS -->
| 路径 | 大小 | 怎么来的 |
| --- | --- | --- |
| `crud-rag-subset/raw/split_merged.json` | 26 MB | `crud-rag-subset/build_subset.ps1` |
| `crud-rag-subset/eval-expanded/{corpus,qrels}.jsonl` | 11 MB | `scripts/build_eval_corpus.py`（不联网） |
| `crud-rag-subset/eval-expanded/emb_cache_4096.jsonl` | 523 MB | `scripts/probe_mrl_quality.py`，5,681 篇 @4096 维 |
| `crud-rag-subset/eval-expanded/emb_cache_queries_4096.jsonl` | 220 MB | 同上 + `scripts/embed_queries.py`，2,394 条 query（独立 prompt） |
| `tidb-rag-curated/documents/` | 6.6 MB | `tidb-rag-curated/download_curated.ps1` |
| `indexes/tidb/dense_cache.jsonl` | 161 MB | `scripts/build_index.py --embed --publish`，1,832 chunks（付费） |
| `indexes/tidb/{sparse_index.json,state.json,milvus.db}` | 2.1 MB / 263 KB / — | 同上；发布词表、状态与本地库 |
| `indexes/tidb/eval/{generation,verification}_cache.jsonl` 等 | — | `scripts/build_tidb_queries.py --generate/--verify`；490 pairs / 980 queries（付费 chat） |
| `indexes/tidb/eval/query_embeddings_4096.jsonl` | — | `scripts/build_tidb_pool.py --embed`（付费 embedding） |
| `indexes/tidb/eval/rerank_scores_top100.jsonl` | — | `scripts/build_tidb_pool.py --rerank`（付费 rerank） |
| `indexes/tidb/eval/{runs,pool}.jsonl`、`pool_report.json` | — | `scripts/build_tidb_pool.py`；24,525 slots（离线） |
| `indexes/tidb/eval/judging_cache.jsonl` | — | `scripts/build_tidb_qrels.py --judge`；3,287 batches（付费） |
| `indexes/tidb/eval/qrels.jsonl`、`qrels_report.json` | — | `scripts/build_tidb_qrels.py --finalize`；980 qrels（离线） |
| `indexes/tidb/eval/quality_report.json` | — | `scripts/evaluate_tidb_retrieval.py`；source-clustered CI / paired source-cluster bootstrap / Holm（离线） |

以上全部是本地输入或派生产物，均不得提交。TiDB 链路的付费步骤不止索引 embedding：还包括 QG/验证、query embedding、rerank 与 qrels judging；缓存完整后的 pool、finalize、指标计算和文档同步才是离线步骤。
<!-- END TIDB-LOCAL-ARTIFACTS -->

<!-- BEGIN H-HYBRID-MRL1024-ARTIFACT -->
- `crud-rag-subset/eval-expanded/h_hybrid_rrf_mrl1024_report.json` — `scripts/evaluate_h_hybrid_mrl1024.py`；5,681 docs / 2,394 queries，4096→1024 双侧前缀 L2 重归一化，A/E/H/G 聚合 CI + paired tests/Holm（完全离线）。

该报告、有效矩阵 fingerprints 与所有输入继续位于目录级 gitignore 边界；cache miss 会失败，不会读取 `.env` 或调用 embedding/rerank provider。
<!-- END H-HYBRID-MRL1024-ARTIFACT -->

<!-- BEGIN M8-LOCAL-ARTIFACTS -->
- `indexes/tidb/eval/{m8_http_samples,m8_http_report}.json` — `scripts/bench.py` 经 HTTP 测量；samples 仅含 status / elapsed / 八阶段秒数，report 仅含聚合值。当前 `tidb-docs-exact-rrf10-cached-query-no-rerank-v1` 为 980 个正式请求；由 `scripts/sync_m8_docs.py` 校验 canonical SHA-256 并从 samples 精确重算后才同步文档。

M8 artifacts 继续位于 `indexes/` gitignore 边界，禁止加入 query、passage、doc id、embedding、rerank score 或 provider payload；不同 provider/cache profile 必须各自命名与报告。
<!-- END M8-LOCAL-ARTIFACTS -->

<!-- BEGIN M7-CHUNK-SWEEP -->
- `indexes/tidb/eval/chunk_sweep/v1/` — `build_tidb_chunk_sweep.py` 规划并认证 256/400/800 profile；`evaluate_tidb_chunk_sweep.py` 完全离线重建 BM25/dense/RRF、source collapse、numeric samples 与 source-cluster CI/paired bootstrap/Holm report。

M7 需补齐的 document vector ID 仅为 256/800 相对 canonical 400 缺失的 exact chunk IDs，固定 batch=16；不调用 query embedding、rerank、chat 或 Milvus。所有 cache、runs、qrels 映射与报告均位于 `indexes/` gitignore 边界。
<!-- END M7-CHUNK-SWEEP -->

## 发布锁与回滚

TiDB canonical artifact 的 publisher 先拿各自 operation lock，再只在最终本地发布阶段拿
`indexes/tidb/eval/.artifacts.lock`；evaluator 与文档同步则在 load → 重算认证 → publish 全程持有
该共享锁。付费 API 调用不包在共享锁内。`replace_files()` 保证 Python 异常时回滚且 marker 最后发布，
但**不承诺进程强杀下的 crash-atomic bundle transaction**。

## 嵌入缓存

已有完整嵌入缓存时，维度消融可以离线重跑（`dimensions=n` 实测就是前缀切片，
全部维度档共用这一份 4096 维向量）。缓存按批 append，中断可续。

## 已知的技术债

- 缓存格式仍是 JSONL 存十进制浮点，**比 float32 二进制大 5.6 倍**（90 KB/条 vs 16.4 KB）。
  model / prompt 已由同目录 sidecar 防止静默混用，但缓存键本身仍只有 id；M2 后续可按
  float32 + 键含模型重写，代价是重建现有缓存。
