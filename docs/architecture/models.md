# Qwen3 嵌入、重排与供应商调研

> 从[架构验证记录](../architecture-decision.md)拆出，保留原节号和当时的判断。版本、报价和进度仅适用于原记录。当前行为见[规格导航](../index.md)，后续工作见[路线图](../roadmap.md)。

## 4. Qwen3 两个模型的正确用法

### 4.1 Instruction 前缀（最多人踩错的地方）

权威来源是 `config_sentence_transformers.json`，字节精确：

```
"query":    "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"
"document": ""
```

**`Query:` 后面没有空格。** 注意模型卡自相矛盾：Python helper 是 `f'Instruct: {task}\nQuery:{query}'`（无空格），同一页的 TEI curl 示例却写 `Query: What is...`（有空格）。以 JSON config 为准（SentenceTransformers 实际应用的就是它）。

**非对称**：document 侧 prompt 是空字符串，**文档不加任何前缀**。两边都加前缀会静默掉几个点的 R@1 且不报错。

项目按语料使用两份不同的查询合同；以下是实际常量，不能互换或改写后复用旧查询缓存：

```python
# TiDB：scripts/serve.py 的 QUERY_PROMPT
TIDB_QUERY_PROMPT = (
    "Instruct: Given a Chinese question about TiDB, retrieve the documentation "
    "passage that answers it\nQuery:"
)
# CRUD 新闻：src/zhrag/embedding_contract.py 的 QUERY_PROMPT
CRUD_QUERY_PROMPT = (
    "Instruct: Given a Chinese question, retrieve the news passage that answers it\nQuery:"
)
# query_text = 对应的前缀 + q；两种语料的 document 侧均为原文、无前缀。
```

**指令写英文**，即使语料是中文。Qwen 明说：「In multilingual contexts, we also advise users to write their instructions in English, as most instructions utilized during the model training process were originally written in English.」不加 instruct 掉 1%–5%。（⚠️ 这是通用建议，不是在 TiDB 文档上的实测——顺手做个中英 instruction 的 A/B，两次跑，又是一行诚实消融。）

### 4.2 pooling / normalize（自建推理时才需要）

`pooling_mode_lasttoken: true`，`padding_side` 必须是 `'left'`，最后必过 `F.normalize(p=2, dim=1)`，`similarity_fn_name = cosine`。右 padding + 朴素 `hidden[:, -1]` 会拿到 pad token 的向量——**不报错，只是全错**。

### 4.3 MRL 策略

MRL 就是切片 + L2 重归一化（`modules.json` 是 `[Transformer, Pooling(lasttoken), Normalize]`，`truncate_dim` 在 Normalize 之前切）。

**没有任何官方来源发布过 2048/1024/512 的质量损失表**——arXiv v3 全文里 "MRL" 只出现两次，都在 Table 1 的表头注释里，"Matryoshka" 出现 0 次。任何引用「1024 维只掉 1%」的人引的是 BGE-M3 或 OpenAI，不是 Qwen。

**这是你最高价值的原创消融**：4096 / 2048 / 1024 / 512 四档，跑 5,681 文档的 R@1 / MRR@10。存储侧 1,832 chunks 从 30.0 MB → 7.5 MB（-75%）。

先做一个 5 分钟验证：同一段文本分别请求 `dimensions=4096` 和 `dimensions=1024`，检查 1024 维向量是否等于 4096 维前 1024 分量的 L2 重归一化。**若是，你可以只存一份 4096 维向量、客户端任意截断**，不必重嵌入。

SiliconFlow 的 `dimensions` 是离散白名单，8B 支持 `[64,128,256,512,768,1024,1536,2048,2560,4096]`。

### 4.4 Rerank 用法

Reranker **不是传统 cross-encoder**，是因果 LM 在 yes/no logits 上打分：`score = exp(logsoftmax([false_logit, true_logit])[1])`。线上格式（注意尖括号，与 embedder 的裸 `Instruct:`/`Query:` **不同**）：

```
prefix = '<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n'
body   = '<Instruct>: {instruction}\n<Query>: {query}\n<Document>: {doc}'
suffix = '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
```

截断是 `truncation='longest_first'`，`max_length` 已扣掉 prefix+suffix token 数——**被砍的永远是文档，不是脚手架**。

**候选深度必须 > 10。** Qwen 自己的评测基准是 **top-100**。你实测的 ALL-gold@10 是 1doc 99.9% / 2docs 87.3% / **3docs 68.9%**——top-10 重排窗口会把 3docs 任务的天花板锁死在 68.9%。跑 **top-50 和 top-100 两档**作为消融。

### 4.5 Provider、价格、限流

> **⚠️ 2026-08-18 更正：实际在用的不是 SiliconFlow。** `.env` 指向已配置的中转端点，
> 一个 One Hub 中转站，模型为 `Qwen/Qwen3-Embedding-8B` 与 `Qwen/Qwen3-Reranker-8B`（**没有 4B**，
> 所以消融表的 K 行「4B vs 8B」跑不了）。下表所有 SiliconFlow 特有结论——`normalize` 默认值、
> `dimensions` 白名单、`/v1/rerank` 的 `instruction` 字段、RPM/TPM——**对该中转站均未经验证**，
> 后端接的是谁不透明。已实测的部分见 [§13](verification.md)。两个实测到的行为差异：
>
> 1. **该 key 分组限时段调用（09:00–18:00）**，窗口外返回 HTTP 403 `one_hub_error`；
> 2. **Cloudflare 拦截 `Python-urllib/3.x` 默认 UA**，返回 HTTP 403 `error code 1010`。
>    两者状态码相同且都不是鉴权失败，不读 body 会误判成 key 有问题。必须显式设置 `User-Agent`。

当前实现只把 **One Hub relay** 当作已验证 provider。旧调研中的 SiliconFlow / DeepInfra / 百炼价格、
白名单与限流可作为换站时的线索，但不能用来描述当前端点，更不能拿 SiliconFlow 标价反推这次账单。

已验证的 transport 契约：显式 `User-Agent`（否则 Cloudflare 403/1010）、最多 7 次尝试、5 秒起步且
60 秒封顶的长退避、尊重 `Retry-After`（最多 300 秒），以及对 429/500/502/503/504/520 和连接重置
重试。429 在该站表示上游负载饱和，不是配额耗尽。HTTP 400 没有 blanket retry：它也可能是请求错误；
本轮少量看似瞬态的 400 在人工确认 checkpoint 后用原请求单条续跑成功。

**成本结构只保留行为结论，不保留未验证价格结论。** Rerank 输入远大于 embedding，必须缓存；本轮
2,394 × 100 = **239,400** 个 `(query_id, doc_id)` 分数只打一次，top-50/100 是同一缓存上的离线
窗口消融。缓存按 query 的完整响应追加，sidecar 绑定 model、endpoint、instruction、候选与输入指纹；
它连同 embedding cache 都是语料派生物，**只留本地并 gitignore，绝不提交**。

> ⚠️ 本轮评分跨多个时间段断点续跑且 query 顺序按 task/arity 排列；relay 没有暴露后端部署 revision。
> 未观察到缓存污染或漂移，但跨 arity 结论依赖 endpoint stationarity。后续 provider 应记录可用的
> request id / response model / deployment revision，并随机化或交错 arity 的请求顺序。

---
