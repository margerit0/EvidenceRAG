# 嵌入/重排供应商（`.env`，不入库）

默认环境配置使用 One Hub 中转站，[供应商调研 §4.5](../architecture/models.md#45-provider价格限流)中
SiliconFlow 特有的结论对该中转站均未经验证。变量名是 `Embedding_API_KEY` /
`Embedding_BASE_URL` / `Embedding_MODEL_NAME`（ReRank_ 同理），注意**首字母大小写不规则**。

文档调查另支持[按调查切换到硅基流动](../agent.md#启用服务)，通过本机 `.env` 的
`SILICONFLOW_API_KEY` 启用。

三个已实测的坑：

- **必须显式设 `User-Agent`。** Cloudflare 对 `Python-urllib/3.x` 返回 403 `error code 1010`，
  和鉴权失败长得一模一样。
- **429 是「上游负载已饱和」**，不是配额，清除时间由对方决定。退避要长（当前 7 次、最长 60s、
  尊重 `Retry-After`），1/2/4 秒的阶梯会白扔掉整轮嵌入。
- **同一段文本两次请求结果不同**（cos ≈ 0.999931）。批式 GPU 规约顺序所致，不是 bug。
  后果：向量相关的测试**只能带容差，不能断言相等**；任何比这更接近的两个向量不可区分。
