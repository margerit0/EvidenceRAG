# 知识库发布 Specification

## Purpose

让管理员在切换生效版本前核对变化。

[实现入口](../../../src/zhrag/library_releases.py) · [草稿准备与确认](../../../src/zhrag/library_imports.py) · [并发发布测试](../../../tests/test_github_ingestion.py) · [预览、重试与过期回滚测试](../../../frontend/integration/identity.spec.ts)

## Requirements

### Requirement: 发布确认

系统 SHALL 在准备导入或移除时展示差异，确认发布后才对新调查生效。

#### Scenario: 移除尚未发布

- **WHEN** 管理员准备移除文件但尚未确认发布
- **THEN** 新调查仍使用原发布版本。

### Requirement: 回滚确认

系统 SHALL 依据预览时的当前版本校验回滚请求。

#### Scenario: 回滚预览过期

- **WHEN** 预览回滚后其他管理员先发布了新版本
- **THEN** 返回 409 `stale_library_release`，保留其他管理员发布的版本。

### Requirement: 过期草稿

系统 SHALL 在确认发布时比较预览对应的基础版本与代次。

#### Scenario: 并发发布

- **WHEN** 两个草稿基于同一代次且第一个已发布
- **THEN** 第二个草稿返回 `stale_library_release`，不能覆盖先发布的版本。

#### Scenario: 回滚后版本号与旧草稿的基础版本相同

- **WHEN** 预览后知识库先发布新版，随后回滚到预览时的版本
- **THEN** 使用旧代次发起的新切换仍被拒绝，管理员需刷新后重新准备。

### Requirement: 并发准备

系统 SHALL 对同一知识库的导入准备实行互斥。

#### Scenario: 两个来源同时准备

- **WHEN** 一个来源还在准备向量，另一个来源请求准备同一库的草稿
- **THEN** 后一个请求返回 409 `import_busy`，不干扰正在准备的草稿。

### Requirement: 切换收据

系统 SHALL 在核验权限后按库和请求标识复用已成功的切换收据。

#### Scenario: 回滚成功但客户端未收到响应

- **WHEN** 管理员使用相同请求标识和相同参数重试已完成的回滚
- **THEN** 返回原收据中的生效版本、前一版本和代次，不再次切换。

#### Scenario: 同一标识改换目标

- **WHEN** 已成功的切换命令使用相同请求标识指定不同目标
- **THEN** 返回 `idempotency_conflict`，生效版本和代次保持不变。
