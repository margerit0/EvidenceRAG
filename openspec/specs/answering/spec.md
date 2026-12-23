# 快速问答 Specification

## Purpose

让单库追问使用当前证据并保留可追溯的引用。

[实现入口](../../../src/zhrag/service/quick_answers.py) · [相关测试](../../../tests/test_identity_p0.py)

## Requirements

### Requirement: 追问检索

系统 SHALL 只接受同账号同库的上轮标识，并在当前发布版本重新检索。快速问答根据当前问题对前文的依赖选取历史，不为此增加检索、嵌入、重排或生成调用。

#### Scenario: 跨版本追问

- **WHEN** 两轮之间发布了新版本且用户发起追问
- **THEN** 新答案仅引用本轮检索到的证据。

#### Scenario: 独立问题切换主题

- **WHEN** 同一会话从数据库备份换到员工年假申请
- **THEN** 检索和生成不携带备份问答，仍校验和保存原上轮标识。

#### Scenario: 连续追问

- **WHEN** 切换主题后用户连续以指代或省略形式追问
- **THEN** 在最近三轮内保留当前主题所需的上下文，不重新引入切换前的内容。

#### Scenario: 校验上轮标识

- **WHEN** 独立新问题携带其他账号或其他库的上轮标识
- **THEN** 拒绝请求，不调用检索或生成。

### Requirement: 原件访问

系统 SHALL 按该轮版本定位原件并重新校验访问权限。

#### Scenario: 撤权后查看历史原件

- **WHEN** 用户失去该库权限后打开旧引用原件
- **THEN** 服务拒绝读取原件。

### Requirement: 跨进程幂等

系统 SHALL 按账号和请求标识防止重复生成。

#### Scenario: 并发重试

- **WHEN** 同一请求尚在生成时另一个进程收到相同请求
- **THEN** 返回 409 `quick_answer_in_progress`，成功完成后重试复用原轮次。

### Requirement: 请求冲突

系统 SHALL 拒绝绑定到不同输入的同一请求标识。

#### Scenario: 重复标识改变问题

- **WHEN** 同一账号用已完成请求的标识提交不同问题
- **THEN** 返回 409 `quick_answer_request_conflict`。

### Requirement: 重放授权

系统 SHALL 在重放已完成请求时再次核验知识库权限。

#### Scenario: 成员已被移除

- **WHEN** 撤权后使用原标识重试已成功的问答
- **THEN** 返回 403 且不泄露历史回答。
