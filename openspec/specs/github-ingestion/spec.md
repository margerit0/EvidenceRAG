# GitHub 只读接入 Specification

## Purpose

按指定仓库、分支与目录固定提交，核对差异后再发布。

[实现入口](../../../src/zhrag/github_ingestion.py) · [相关测试](../../../tests/test_github_ingestion.py) · [GitHub 客户端](../../../src/zhrag/github_app.py)

## Requirements

### Requirement: 登记权限

系统 SHALL 仅允许已获目标受限库成员授权的管理员登记 GitHub 来源。

#### Scenario: 登记到全员库

- **WHEN** 管理员尝试把仓库接入全员库
- **THEN** 返回 409 `github_private_library_required`，不创建来源。

#### Scenario: 管理员未加入目标库

- **WHEN** 管理员未获该受限库的成员授权就尝试登记来源
- **THEN** 拒绝登记，不能借管理权限读取仓库资料。

### Requirement: 采集范围

系统 SHALL 按指定仓库、分支和目录遍历文件，保留路径大小写，并列出跳过项。

#### Scenario: 目录内含特殊条目

- **WHEN** 指定目录包含仅大小写不同的两个普通文件、符号链接、子模块和 Git LFS 指针
- **THEN** 分别保留两个文件，列出后三类跳过原因，不跟随链接或采集同级目录的文件内容。

### Requirement: 固定提交

系统 SHALL 在目录树不完整时记录选定的提交，禁止将部分清单当成完整快照。

#### Scenario: 回退遍历仍被截断

- **WHEN** 递归结果不完整且逐层遍历也未取全
- **THEN** 记录 `github_tree_incomplete` 和待处理提交，不推进采集版本。

### Requirement: 下载续传

系统 SHALL 在同一提交上继续未完成的下载。

#### Scenario: 下载中途分支前移

- **WHEN** 部分文件已下载，网络中断后分支指向新提交
- **THEN** 重试仍处理原提交，已完成的文件无需重复下载。

### Requirement: 限流处理

系统 SHALL 将有明确限流信息的响应作为可重试失败。

#### Scenario: 遇到限流

- **WHEN** GitHub 返回 429，或返回 403 且明确指示限流余额为零或提供 `Retry-After`
- **THEN** 按 `github_rate_limited` 安排重试，限流本身不触发隔离。

### Requirement: 来源隔离

系统 SHALL 在无法确认仓库访问权时隔离来源，阻断整个受影响库的内容访问。

#### Scenario: 核对时仓库授权已撤销

- **WHEN** 已发布来源在核对时确认无权读取仓库
- **THEN** 拒绝读取该库的历史调查和引用原件，禁止发布与回滚，其他库仍按各自授权访问。

#### Scenario: 未核验即恢复

- **WHEN** 管理员在隔离后尚未完成权限核验就请求恢复
- **THEN** 返回 409 `github_access_unverified`，保持隔离。

#### Scenario: 授权恢复尚未确认

- **WHEN** 隔离后核验成功但管理员尚未解除隔离
- **THEN** 保持库的内容访问限制。
