# 验证清单与历史待办

> 从[架构验证记录](../architecture-decision.md)拆出，保留原节号和当时的判断。版本、报价和进度仅适用于原记录。当前行为见[规格导航](../index.md)，后续工作见[路线图](../roadmap.md)。

## 13. 验证事项清单

**工作台与后续离线工程（2026-10-07）**

- [x] **受限调查与网页进度合同。** `/api/investigate` 与 `/api/investigate/stream` 已实现，覆盖白名单工具、证据读取、追问、预算与合作取消；网页 SSE 与供应商流式开关独立。规划和答案复核为各自默认关闭的可选能力，功能回归不替代完整链路的真实质量验收。见 [调查合同](../agent.md)。
- [x] **React 工作台与调查模型选择。** 冰川流线、RAG 品牌、浅深主题、响应式检查器、引用阅读、逐次调用导航和动效已完成。输入框右下角、发送按钮左侧的 DeepSeek / GLM 入口选择下一次调查模型；服务端白名单、共享并发、每次模型固定和 ASCII 模型身份合同均已验证。阶段交付与完整门禁见 [前端交接](../archive/frontend-next-session.md#验证与产物)。
- [x] **可复现合成演示与生产预览。** [演示指南](../workbench-demo.md)已进入 README；本机 TypeScript/Vite 构建与生产预览上的完整调查、需要补充信息、证据不足三条既有浏览器回归通过。演示不依赖后端、密钥或本地索引；按脚本播放，不证明模型效果。
- [x] **旧工作树差异审查。** 基于本地 `main` / `9278053` 在 `codex/branch-sync-review` 完成三个旧文件的语义核对：有效能力已覆盖或被后续合同替代，无需迁移。旧工作树、HEAD 与未提交修改保留；证据见 [同步结论](../archive/branch-sync-handoff.md)，后续新修改需重新核对。
- [ ] **手动短录屏（用户负责）。** 操作步骤已提供，用户明确自行录制；不由开发代理启动录制任务或安装录制组件，也不把视频记为已交付。
- [ ] **离线审核与报告正式化。** 复用 `scripts/review_agent.py`、`eval/agent_review.py` 及既有本地报告器，只补通用认证与报告缺口；保持多来源统计合同，单来源仅作描述性报告。验收要求完全离线重算、缺档/指纹漂移失败、旧文件和评分不变，不重做已完成的 v2 任务审核。
- [ ] **离线失败回放。** 复用已保存的最终响应与原创合成 SSE，分别回放解析、协议和预算失败；缺少正文或请求状态时标为不可回放，摘要漂移可检测，新结果使用独立目录。通用入口仍待交付。
- [ ] **调查质量、稳定性与完整可选链路的系统验收。** DeepSeek 与 GLM 各一次真实调查及引用核验已完成，但不足以证明模型优劣、稳定性或规划/答案复核的全链路效果。新付费评测与公网发布另行安排；详细证据和下一步顺序见 [精简交接](../archive/frontend-next-session.md)。

**🔴 阻塞级（做别的之前先做）**

- [x] **Milvus Lite 3.2.0 在 Windows + Python 3.13.5 上的冒烟测试**：已在隔离 `.venv-verify-milvus` 中安装 `pymilvus==3.0.1` + `milvus-lite==3.2.0`，并验证 4096-dim dense、sparse inverted index、`hybrid_search` + `RRFRanker`。结果：**PASS**。提交版脚本：`scripts/smoke_milvus_lite.py`。两个 Windows 特有坑已固化进脚本：① `pymilvus==3.0.1` 的 `[milvus-lite]` extra marker 明确排除了 `win32`，所以 Windows 上必须显式安装 `milvus-lite==3.2.0`；② `MilvusClient.close()` 返回后 `LOCK` 仍可能被 native 后台线程短暂持有，故用 worker subprocess 作为可靠的清理边界。
- [x] **`bert-score` 0.3.13 能否在 Python 3.13.5 + 当前 transformers 上装并跑通**：隔离 `.venv-verify-bert` 安装成功，`bert-score==0.3.13` + `transformers==5.15.0` + `torch==2.13.0` 可 import；`BERTScorer(lang='zh', rescale_with_baseline=True)` 端到端评分也通过。模型下载需可访问 Hugging Face（本机直连超时，使用 `HF_ENDPOINT=https://hf-mirror.com` 通过）。注意 distribution metadata 是 0.3.13，但模块内 `bert_score.__version__` 仍写 0.3.12，这是上游版本字符串不一致，不影响运行。
- [x] **返回的 embedding 是否已 L2 归一化**（无文档）：**已验证 = 是**。6 条长度从 1 字到 270 字的输入，L2 范数全部落在 `1.0 ± 7e-08`（跨输入极差 `6.98e-08`），是 float32 舍入量级而非真实偏差。**索引前无需客户端归一化，COSINE 与 IP 等价。** 复现：`uv run python scripts/verify_embedding_api.py`。
- [x] **relay 的 403 是本机代理造成的，不是 key / UA / 语料内容（2026-09-02 实测）。** `--generate` 的第一次真实调用返回 `HTTP 403`，响应体是 Cloudflare 的 HTML 拦截页（`Server: cloudflare`、`CF-RAY: a3469000189e2847`、标题「访问已被拦截」），**没有** `error code 1010`；未鉴权的 `GET /` 与 `/v1/models` 同样 403，裸 `ping` payload 同样 403，项目 UA / 浏览器 UA / `curl` UA 结果一致——所以既不是鉴权也不是 WAF 对语料内容的规则。根因是 shell 里的 `HTTP_PROXY`/`HTTPS_PROXY=http://127.0.0.1:55430`：该代理出口 IP `81.31.232.59` 被 Cloudflare 封禁。**把这两个环境变量从进程环境里清掉后，同一个未鉴权 GET 立即变成 `HTTP 401`（即已到达 relay），真实付费调用随后全部成功。** ⚠️ 排查陷阱：`urllib.request.build_opener(ProxyHandler({}))` 在本机**没有**真正绕过，仍返回 403，据此会误判成「直连也被封」；有效做法是在子进程环境里 `env -u HTTP_PROXY -u HTTPS_PROXY ...`。这与 Milvus Lite 那条相反——那里是要把 `127.0.0.1,localhost` 加进 `no_proxy`，这里是整个 relay 都不能走代理。

**🟡 影响架构决策**

- [x] **`dimensions` 截断是「切片+重归一化」还是训练过的 MRL head**：**已验证 = 切片**。判据不能用绝对阈值，因为该 provider 自身不可重现——同一段文本分两次请求，余弦只有 `0.999931`。以此为噪声底，客户端切片与原生 `dimensions=n` 的余弦在 512 / 1024 / 2048 三档分别是 `0.999932 / 0.999932 / 0.999934`，**全部落在噪声底之上**：切片与原生的差异，不大于同一次调用重跑一遍的差异。排序检验同样通过（20 条近义句，top-1/3/5/10 集合重合 100%，分数扰动仅为相邻名次间隔的 7%）。**结论：只存一份 4096 维向量，MRL 消融（M6）纯客户端切片完成，零额外 API 调用、零额外存储。** 注意这只说明消融**怎么跑**，不说明 1024 维的质量——那正是 M6 要测的。
- [x] **Zilliz Cloud Free 长期闲置是否会被删除/挂起**：官方 [pricing](https://zilliz.com/pricing) 明确 Free 为 5 GB / 2.5M vCUs per month / up to 5 collections；pricing FAQ 明确“suspended”状态会停止 vector database costs，但 storage costs continue until deletion。官方 [limits](https://docs.zilliz.com/docs/limits) 没有写“闲置 N 天自动挂起/删除”，也没有 Free 专属的闲置删除倒计时。官方 [Terms and Conditions](https://zilliz.com/terms-and-conditions) 则保留较宽的服务终止权，并写明终止后“不承担保留已终止集群或备份快照中数据的义务”。结论：**没有证据支持“闲置 4 周必删”，但也不能承诺永久保留**；不要把 Zilliz Free 当唯一的服务可用性保障，部署前保留本地/可重建 artifact，并在控制台确认具体 region/plan 条款。
- [ ] **Zilliz Cloud Free 跑的是 Milvus 2.6.x 还是 3.0.x。** 3.0.0 于 2026-07-29 GA，托管云通常滞后。建好集群后从版本端点确认，不要信营销页。
- [x] **embedding 是否可逐位重现**（新增项，实测发现）：**否**。同一段文本分两次请求，余弦 `0.999931`（≈ 每分量 1e-3 量级）；同一批次内重复则**通常**逐位相同，但三次观测中有一次不是。成因是批式 GPU 推理的规约顺序随 batch 形状/位置变化，不是错误。三条后果：① `(text, model)` 缓存依然正确，但**单元测试只能带容差比较，绝不能断言相等**；② 任何比 `1 - 6.9e-05` 更接近的两个向量在本 provider 上不可区分——这也是判定「切片 vs 训练头」必须以它为基准的原因；③ 上报向量相关数字时要标注它，否则复现者会以为自己配错了。
- [ ] **TiDB Cloud Starter 免费实例长期闲置是否归档/删除。** `serverless-limitations.md` / `serverless-faqs.md` 里 grep 不到任何相关条款——可能确实没有，也可能在文档仓库外的控制台页面。
- [ ] **`pingcap/docs-cn` 的 pinned commit `26f202bc` 是在 TiDB v7.0 之前还是之后。** README 说 CC BY-SA 3.0 是「自 TiDB v7.0 起」适用，确认你的快照落在该声明覆盖范围内。
- [ ] **就 CRUD_RAG 的许可开一个 issue**（无 LICENSE 文件 + 8 万篇新闻无出处）。一个礼貌的 issue 零成本、可能拿到明确答复，且在 402 star 的仓库上本身就是可见的尽职信号。

**🟢 影响指标可信度**

- [x] **你现有的 `paired_bootstrap_test` 实现是否统计正确**：**已于 2026-08-19 审计，实现本身成立。** 三个问题的答案：重采样的是**配对的 query**（逐查询分差作为一个单元重采样，不是对两臂各自自举）；**单尾**（`treatment > baseline`，所以 p=0.60 意味着「没有证据说 treatment 赢」，不是「baseline 赢」）；Holm-Bonferroni 已实现且已用于 MRL 全表。审计另修了两处并新增一处：
  ① **蒙特卡洛分辨率地板**——估计量是 `(count+1)/(resamples+1)`，10,000 次重采样下最小可表示的 p 是 `9.999e-05`。0/10,000 个零分布样本达到观测值时，只能说 add-one **估计停在地板**，不能把它写成“真实 p `< floor`”。经 Holm 后还必须传播地板 provenance。当前统一用 `†` 标记（MRL 的 64 维为 `0.001†`），并明确它不是 `<` 上界；`bootstrap_p_floor()` 与 `holm_floor_flags()` 负责这一口径。
  ② **`observed <= 0` 直接返回 1.0 的短路**——保守、不产生假阳性，但会把一族真值各异的 p 压成同一个 1.0 再喂给 Holm。已改走通用路径；**副作用是 MRL 表 512 维那行的 p 从 1.000 变为 0.684**，README 与本文档已按硬规则 3 重出。
  ③ 二元指标新增 **`mcnemar_exact`**（精确、无下界、无种子、跨机器同值）与 **`win_loss_tie`**。dense vs BM25 的判定即由前者给出。⚠️ 注意 `recall_at_k(..., 1)` 在 2docs/3docs 上不是二元的（会返回 0.5 / 1/3 / 2/3），McNemar 会拒绝它——这是特性不是缺陷，混 arity 的列联表会把「部分得分变化」计成胜负。
- [x] **CRUD-RAG 论文 Table 8 的 baseline 数字**：已对照 arXiv `2401.17043v3` 的 HTML `S4.T8` 与 PDF 第 26 页核对实际引用的四行；固定证据保存在 `docs/evidence/crud_rag_table8_v3.json`，并记录 PDF SHA-256 `2e4ae0cb708fdca9d96bcf8d1c0713dae121195a0a31b78e3132e9ef4fa7db8a`。该文件只含 aggregate-only facts，不含语料或答案；数值仍不能当作本项目实现的 golden test。
- [ ] **GitHub Actions `windows-latest` Python 的实际默认 codepage**。预期是 cp1252（美式 locale）而非你的 cp936——它复现的是「非 UTF-8 默认」，不是你的具体环境。要精确复现 cp936 得强制 locale 或在某个 job 里设 `PYTHONIOENCODING=gbk`。
- [x] **生成指标 canonical 路径是否需要 `rouge-chinese` / `sacrebleu`**：M9a 已冻结 provider-free 的独立 token-level BLEU-4 与 ROUGE-L 合同，并用合成测试固定 clipping、brevity penalty、LCS 和 fail-closed 语义；`rouge-chinese` 与 `sacrebleu` 不再是 runtime 依赖。若未来做第三方数值对照，必须另列 provenance，不能与 canonical 列混用。
- [ ] **DeepInfra 的 Qwen3-Embedding-4B 标价 $0.020/M、比 8B 的 $0.010/M 贵一倍**，这个反常价格可能是促销或过期数据。做预算前在实时页面确认。
- [ ] **英文 instruction 与中文 instruction 在你的中文语料上到底哪个好。** Qwen 基于训练数据来源推荐英文，但那是通用建议不是在 TiDB 文档上的实测。两次跑，同一评测，又一行诚实消融。
- [x] **hybrid 到底能不能在你的 5,681 语料上打赢 char-bigram BM25 的 75.9%。** **能，且显著。** 离线 RRF 融合 dense-4096 与 BM25 两条 run：**R@1 79.9% / MRR@10 0.881**，对 BM25 **+4.00pp**（65 胜 33 负，McNemar 精确 p = **1.6e-03**）。同时**修正了本条此前的一个错误结论**：dense 单臂并没有「赢」——+2.12pp、95% CI **[−0.88, +5.12]pp**、p = **0.199**，**不显著**。当初「两臂接近不等于融合无用」的判断被证实了：列联表 538 / 69 / 86 / 107，φ = 0.455，并集 oracle 上限 **86.6%**；且一臂 rank-1 落空时 gold 在另一臂里 83–88% 落在前 3、掉出 top-100 的是 0.0%。三条工程结论：**融合深度 10 与 100 的逐查询 R@1 逐位相同**（0/800 条 top-1 改变）；k 从 60 调到 10 只动 0.1pp；**唯一有效的旋钮是权重**（0.3/0.7 是全表唯一显著优于 dense 单臂的配置，16 胜 4 负，Holm p=0.047）。复现：`uv run python scripts/compare_dense_bm25.py`（不联网）。⚠️ 四个融合配置是在同一批 800 条上选出又汇报的，最好那行是上界不是泛化估计。
- [x] **2docs/3docs 分层结果。** 已于 2026-08-20 完成。按实际 gold 数分组（809 / 802 / 783）后，dense vs BM25 的 `hit@1` 为 +1.98 / +0.37 / +4.34pp，配对 95% CI 为 [−0.99,+4.94] / [−3.37,+4.36] / [+0.64,+8.17]pp，12 项二元 family 经 Holm 后 p=1.000 / 1.000 / 0.176，均不显著；但 `ALL-gold@10` 在 arity=2/3 分别 **+6.48pp**（95% CI [+4.24,+8.73]，Holm p=2.81e-07）与 **+15.71pp**（[+12.90,+18.52]，p=1.66e-27）。结论是 **dense 强在找齐证据，不强在把任一证据排第一**。1doc 选出的 RRF k=10/depth=100 在 arity=3 的 ALL@10 又比 dense **低 5.11pp**（[−7.02,−3.19]，6 项 Holm p=1.67e-06），而 hit@1 为 −0.77pp（[−3.58,+2.04]，Holm p=1.000），差异不显著；一套 RRF 配置不能直接外推。复现：`uv run python scripts/compare_dense_bm25.py`（不联网）。
- [x] **rerank 能否在 hybrid 的 79.9% 之上再拿到显著增量。** **已于 2026-08-21 在冻结的 G（dense-4096 + char-bigram BM25，等权 RRF k=10/depth=100）上完成。** 对全部 2,394 条 query 的 top-100 候选统一打分一次（239,400 个 pair），再离线比较 top-50/100。arity=1 的 `hit@1` 79.7%→85.8%，**+6.06pp**（95% CI [+3.34,+8.78]，91 胜 42 负，12 项 Holm p=**0.0003**）；arity=3 的 `ALL@10` 79.3%→86.5%@50 / 86.7%@100，分别 **+7.15pp**（[+4.98,+9.32]，p=**1.32e-09**）与 **+7.41pp**（[+5.24,+9.58]，p=**4.93e-10**）；arity=2 没有 efficacy 项通过校正。top-100 对 top-50 的四个 depth family 中没有显著结果，三个 arity 的 `hit@1` 完全相同，故当前部署证据选择 **top-50**。这不是 dense-1024 结果；H 必须另跑、另存 fingerprint。另有未量化 stationarity 限制：评分跨多个时间段续跑，query 顺序与 arity 相关，而 relay 不暴露后端 revision；未观察到漂移，但跨 arity 解读依赖端点稳定。复现分析：`uv run python scripts/evaluate_rerank.py --analyze --resamples 100000`（完整本地缓存下不联网、不读 key）。

[H 与 M8 自动生成的验收记录](../architecture-decision.md#generated-checks)

- [x] **M9b1 完成后的 provenance hardening（不回退、不重算 M9b1 完成状态）。** 已修复交付后审计发现的三项跨机器/多 profile 风险：① run/reference profile 统一为小写 1–64 字符 canonical slug，并用 `ntpath.isreserved()` 跨平台拒绝结尾句点、`CON` / `COM1` 等 Windows 别名；② `run_crud_generation.py` 与结果文档同步器把 `--artifacts` 固定到项目内 gitignored 的 `indexes/crud/generation/v1/`，并在 status、显式 run/reference 选择、读写或 provider import 前拒绝 artifact 树中现有的 symlink/junction；③ chat provider 不再把缺失/空白 `response.model` 回落为 requested model，generation/QG/reference QA/prediction QA 的 status、resume 与 completion 路径均认证每条 `served_model`。核心生成/cache row contract、prompt、stage DAG 与统计口径未改；chat profile fingerprint 域以及 text-free samples/report provenance envelope 有意升至 v2，公开 artifact 携带固定 `chat_profile_contract_sha256`。旧 v1 sidecar/samples/report 保留在磁盘但不能由新 runner 原地续跑、迁移或发布，实验必须换新 slug 重启。M9b2 仍须在完整 text-free numeric samples/report 重算认证后才能发布数字。
- [ ] **RAGAS / DeepEval 内置指标提示词在中文上的校准度。** 研究只验证了管道（`base_url` 支持、`adapt_instruction` 语义、DeepSeek/Kimi 类），**零中文评测**。人工标 ~50 行，先测判官与你的一致率。

**部署与生态待验证事项**

- [ ] **Langfuse / Opik / Confident AI 的免费额度**（研究阶段定价页被限流）；**Opik 自托管是否强制 Docker/K8s**（未核实，按 Langfuse 类比推断）。
- [ ] **Elasticsearch 若仍在对比范围内**：`dense_vector` 的 `dims` 上限**恰好是 4096**（零余量，换更宽的模型就直接废），且 `infinilabs/analysis-ik` 的 GitHub releases 最新一条停在 2024-05-06，未确认存在兼容 ES 9.5 的 IK 构建。
