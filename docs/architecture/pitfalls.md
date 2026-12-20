# 工程与实验问题记录

> 从[架构验证记录](../architecture-decision.md)拆出，保留原节号和当时的判断。版本、报价和进度仅适用于原记录。当前行为见[规格导航](../index.md)，后续工作见[路线图](../roadmap.md)。

## 12. 踩坑清单

| 坑 | 后果 | 修法 |
|---|---|---|
| **Windows 默认 cp936** | 裸 `open()` 读项目自己的中文文件直接 `UnicodeDecodeError`；`print()` 中文抛 `UnicodeEncodeError`。文件系统编码却是 utf-8（不对称） | 全项目走 `io_utils.py`；ruff 开 **PLW1514** 禁裸 `open()`；CI 加 `windows-latest` leg 且**故意不设** `PYTHONUTF8`/`PYTHONIOENCODING`（设了这条腿就废了）。⚠️ 注意 GH Actions 的 windows runner 大概率是 cp1252 不是 cp936，它验证的是「非 UTF-8 默认」而非你的具体 codepage |
| **`rouge_score` 默认 tokenizer 删光中文** | `tokenize('近千家展商参与了UDE2023博览会')` → `['ude2023']`；好改写打 1.0000、无关句打 0.0000，全靠共享拉丁子串。**产出一整张看起来能发表的噪声表** | 必须传 `tokenizer=lambda t: list(jieba.cut(t))`；上线前用一对「好改写 / 无关句」做判别力自检 |
| **sacrebleu 默认 `13a`；`zh` 是字符级不是词级** | 数字内部自洽但与 CRUD-RAG 表格不可比 | M9a 已冻结独立 token-level 合同；sacrebleu 不再是 canonical runtime dependency，若做外部稳健性对照须单独命名并隔离 |
| **CRUD-RAG 的 `bertScore` 不是 BERTScore** | 是 `text2vec-base-chinese` 句向量余弦；把你的真 BERTScore 和它放同列 = 无意义对比 | 两列分开命名并注明 |
| **CRUD-RAG 默认除掉 BLEU 的 brevity penalty** | 他们的「bleu」不是标准 BLEU，短生成不受惩罚 | M9a 同时报标准 BP 与明确命名的 no-BP 兼容列 |
| **论文 Eq.(2) 与代码的 precision 分母不一致** | 代码版（两次过滤后 `np.mean`）系统性偏高 | M9a 同时报告论文全问题分母与历史代码条件分母 |
| **`@catch_all_exceptions` 返回 `None` + `or 0.0`** | 崩掉的 ROUGE 变成 0.0 混进头条均值（BLEU 因返回 5 元组反而会 TypeError——失败模式还不一致） | 独立实现显式失败计数，任一行失败拒绝出均值 |
| **`Query:` 后面那个空格** | 模型卡自相矛盾（Python helper 无空格 / TEI curl 有空格）。选错 = 全库向量与线上查询前缀不一致，**索引完之后改不了，只能重嵌入** | 以 `config_sentence_transformers.json` 为准（**无空格**），定义成常量，永不改 |
| **文档侧误加 instruct 前缀** | 模型是非对称的，document prompt 是空串。两边都加会静默掉几个点 R@1，**不报错** | 文档原文入库 |
| **`padding_side` 不是 `'left'`（自建推理时）** | 右 padding + `hidden[:, -1]` → 短样本拿到 pad token 向量，全错且无异常 | 用模型卡的 `last_token_pool()`（按 attention_mask 分支） |
| **混淆 COSINE 与 IP 的归一化要求** | COSINE 本身消除非零向量模长，不会仅因未预归一化而改变排序；IP 则受模长影响，不能直接把它当作 cosine | 校验有限值与非零范数；使用 IP 模拟 cosine 时双侧 L2 归一化，MRL 前缀截断后重新归一化。当前 Milvus dense 索引使用 COSINE |
| **只发布集合、不发布词表** | 查询向量的 term index 只在建库那份词表下有意义；换一份就打到恰好占位的词上，**排序静默出错**。而词表默认只活在构建进程的内存里 | 发布路径把 vocabulary+IDF 写成 `sparse_index.json`，查询端先比对 `state.json` 的 fingerprint 再启动；**只有发布成功才写**，否则查询端会加载到没有在线集合与之对应的词表 |
| **把多个 `os.replace()` 当成 bundle transaction，或检查 writer lock 后无锁读取** | 第二个文件替换失败会留下新旧混合 bundle；检查与读取之间也可能被另一个 publisher 换包，使报告认证基于不同版本的输入 | canonical writer 先拿各自 operation lock，再只在最终发布阶段拿 `eval/.artifacts.lock`；evaluator / docs sync 在 load → 重算认证 → publish 全程持有共享锁。`replace_files()` 遇 Python 异常会逆序回滚，report/state marker 最后发布；这只是 exception safety，**不声称进程强杀下的 crash-atomic transaction** |
| **给稀疏字段挂 `FunctionType.BM25`** | Milvus 会重新分词并**覆盖你预计算的向量** | 用 `SPARSE_INVERTED_INDEX` + `metric_type="IP"`，**不挂** BM25 function。Qdrant 上的对称坑：权重里已含 IDF 就别开 `idf` modifier，否则双重计算 |
| **Milvus Lite 的 BM25 IDF 是 segment 局部的** | Lite 的分数在 Standalone/Zilliz 上复现不出来，指标静默失真 | 走客户端稀疏向量（本方案已规避）；若非要用服务端 BM25，出指标的那一遍只在 Standalone 跑 |
| **Milvus Lite 对 data_dir 加文件锁，单进程** | 并行 eval worker 会死锁或报错 | 每个 worker 独立 data_dir，或 eval 跑 WSL2 Standalone |
| **Milvus Lite 在 Windows + Python 3.13 未经上游 CI 验证** | 上游 CI 只覆盖 Windows+3.10 和 Linux+3.10~3.13 | **第一件事**做 10 行冒烟测试（见 [§13](verification.md)），5 分钟去掉整个方案的最大风险 |
| **把 SiliconFlow 限流/价格套到 One Hub** | 会把 relay 的 429 误判成配额，并给出无法核实的成本与墙钟承诺 | 只报告实测：429 是上游负载饱和；显式 UA；7 次长退避并尊重 Retry-After；实际价格单独核对 |
| **重排输入远大于 embedding** | 消融矩阵会反复付同一笔钱 | 统一评分 top-100 一次，top-50/100 离线切窗；分数缓存保持 gitignored，绝不提交 |
| **`无法推断` 是精确字符串比较** | 判官回「无法推断。」被算作「答上了」，静默抬高 recall | 归一化后再比，并记录近似哨兵率 |
| **`bert-score` 0.3.13 停在 2023-02-20** | 整套栈里最可能装不上 Python 3.13 的包 | **设计指标表之前先装**；必要时 pin transformers |
| **CRUD_RAG requirements 装不上** | pin 了 `llama_index==0.9.32` / `langchain==0.1.4` / `pymilvus==2.3.3`，全是 namespace 拆分前版本；上游也没有代码许可证 | **不要安装、复制或移植上游代码**；M9a 只依据公开指标定义做独立实现，并保留 aggregate-only 来源证据 |
| **`corpus_manifest.jsonl` 的 `id` 是内容哈希** | `id == git_blob_sha1` 500/500，内容一变 id 就变，不是稳定身份 | 稳定键 = `path`（500/500 唯一）；变更检测 = `sha256`；chunk id = `hash(path, ordinal, chunk_text)` 保证重跑是 upsert 不是重复插入 |
| **gRPC 遵循 `HTTP_PROXY`，Milvus Lite 走的正是回环 gRPC** | 导出了代理的 shell 里，本机 Lite 连接被路由到代理，报 `code=2, illegal connection params or server unavailable`——**读起来像服务器没起来，其实 TCP 能连、握手被劫**。实测 `GRPC_ENABLE_HTTP_PROXY=0` 单独设**无效**，起作用的是绕行列表 | opt-in 校验脚本自己把 `127.0.0.1,localhost` 加进 `no_proxy`/`NO_PROXY`（见 `scripts/verify_milvus_store.py`），不要在库代码里偷改进程环境 |
| **拿 Milvus 的 delete 计数当业务删除数** | Lite 对不存在的主键写 tombstone 并返回 `len(pks)`，删不存在的行不是错误 | 存储层只报「请求了几行、服务端确认了」；`{added, updated, deleted}` 一律来自 manifest diff |
| **把 `code=100` 当成「alias 还没发布」** | 100 被复用于多种「对象不存在」，若传输层故障恰好带上它，就会把一次连接失败读成「首次发布」，然后覆盖一个从未校验过的 collection | 只认消息里明说不存在的措辞（`not exist` / `not found`），码值不单独作数 |
| **合并相邻小节时丢掉后续标题** | 「甲」「乙」两个兄弟小节合成一块，只有「甲」的路径留在 metadata，「乙」的标题在生成永久 chunk id 与向量之前就消失 | 只把**共同前缀**放进 metadata，各自剩余层级物化进被索引正文（`_materialize_sections`）；改这条会改 chunk 数，README 数字须重出 |
| **README 里「企业级」不能只靠功能清单** | 已有 M8 本机 HTTP 延迟/QPS 证据；M11 现在补齐 provider-free trace contract 与离线 retrieval attribution，但仍缺公网 SLA、provider-included profile、Phoenix/OTEL UI 与生成链路验证 | 保持本机 profile 的边界声明；M12 公网部署后另测生产路径；不要把 M11 写成已完成的外部 tracing 平台 |

---
