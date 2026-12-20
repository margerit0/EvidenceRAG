# ADR 002 · 按持久化边界恢复调查

已采用，整理自[原始决策](../history.md)与[恢复说明](../../resumable-investigations.md)。

只重放进度事件无法确认模型是否已返回，也无法可靠还原累计预算。保存检查点、调用尝试和预算，以执行权和租约约束写入。本地持久模式使用 SQLite，共享模式使用 PostgreSQL。

外部调用与本地写入无法原子提交。已提交结果允许复用，结果未知时停止自动恢复，避免重复调用。代价是部分中断需要人工判断。见[恢复规格](../../../openspec/specs/resumable-investigation/spec.md)。
