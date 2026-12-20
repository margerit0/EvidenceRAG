# Milvus 相关（可选依赖）

`pymilvus==3.0.1` 在 `[project.optional-dependencies].milvus` 里，**默认环境和 CI 都不装**；
`src/zhrag/store/milvus.py` 惰性导入，正常 import `zhrag.store` 不会碰它。真机验证用隔离环境：

```bash
PYTHONPATH=src .venv-verify-milvus/Scripts/python.exe scripts/verify_milvus_store.py
```

⚠️ **导出了 `HTTP_PROXY` 的 shell 里，Milvus Lite 连不上。** gRPC 遵循代理变量，而 Lite 的
服务器就在回环上，于是握手被劫，报 `code=2, illegal connection params or server unavailable`
——TCP 其实连得上，读起来却像服务器没起来。实测 `GRPC_ENABLE_HTTP_PROXY=0` **单独设无效**，
起作用的是把 `127.0.0.1,localhost` 加进 `no_proxy`/`NO_PROXY`（校验脚本已自带）。
