# 项目开发指南

中文 RAG 系统与可复现评估框架。优先保证评估可信、结果可复现。

## 按任务查阅

- 了解项目与实现请看 [README](README.md)、[文档导航](docs/index.md)和[架构概览](docs/architecture/overview.md)。
- 查需求与决策请看[路线图](docs/roadmap.md)、[历史选型](docs/architecture-decision.md)和 `git log`。
- 开发 Agent 或复核质量报告请看 [Agent 运行与审核](docs/agent.md)。
- 调用嵌入或重排服务、验证向量请看 [One Hub 供应商注意事项](docs/development/providers.md)。
- 验证向量库或排查代理请看 [Milvus 本地环境](docs/development/milvus.md)。
- 复现实验请看[评估方法](docs/evaluation.md)。处理缓存、发布锁或同步文档请看[本地产物清单](docs/development/local-artifacts.md)。

## 开发流程

1. 运行 `git status -sb`、`git log -5 --oneline`，检查 `openspec/changes/` 中未归档的变更，在独立分支开发。
2. 按任务阅读 `openspec/specs/<能力>/spec.md` 和相关测试。历史交接仅供追溯，不能据此切换分支或重做审核。
3. 新增或改变对外行为时按 [OpenSpec 流程](docs/development/openspec.md)先写变更与验收场景，验证后归档并同步规格。
4. 保持现有行为的小修、重构与文档纠错可以直接处理。

## 五条硬规则

1. **禁止提交任何语料或派生数据**，包括小样本、切片和嵌入向量。提交前检查暂存区，详见[语料授权边界](DATA_LICENSE.md)。
2. **文件读写统一使用 `zhrag.io_utils`**。本机 Python 默认编码为 cp936，裸 `open()` 可能无法读取中文文件。
3. **README 中的评估数字必须由脚本生成**。更新结果时重新运行同步脚本，禁止手抄。
4. **消融结论必须带 95% CI 和配对检验的 p 值**。使用 `zhrag.eval.metrics`，包括 Holm 校正。
5. **提交前跑完以下门禁**。CI 覆盖 Ubuntu 和 Windows。

## 提交前门禁

```bash
.venv/Scripts/python.exe          # 解释器（uv run python 也行）
uv run pytest                     # basetemp 已固定到 .pytest_tmp（系统 temp 不可写，WinError 5）
uv run ruff check src tests scripts
uv run ruff format --check src tests scripts
uv run mypy                       # strict
```

⚠️ **CI 只检查 `src tests scripts`，不是 `.`。** 在仓库根跑 `ruff format .` 会去格式化
`docs/architecture/models.md` 里的 Python 代码块（ruff 0.16 会格式化 md 内嵌代码）。

⚠️ **打印中文的脚本必须同时 reconfigure `stdout` 和 `stderr`**。只改 stdout 的话，
`SystemExit` 的消息走 stderr，正好是你最需要读的报错会变成乱码。不要设 `PYTHONUTF8`——
那会让 Windows CI leg 失去意义。
