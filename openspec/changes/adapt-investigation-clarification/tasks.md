# Tasks

## 1. 普通调查决策与初检

- [ ] 1.1 在 `tests/test_agent.py` 用原创合成材料和可控动作建立对照，断言纯能力询问和无对象请求不检索，有主题时首次相关搜索早于澄清，集中命中可直接查证。
- [ ] 1.2 更新 `src/zhrag/agent.py` 中普通提示、动作校验及配置指纹，用脚本化模型验证执行意愿在同一输入期间保持有效，错误追问不发布，纠正次数和累计预算受限。
- [ ] 1.3 为概览增加候选绑定、长度和类型校验，测试未知编号、无关旧结果、空命中、全部检索失败、取消和证据不足。断言概览不产生答案块，未读候选不能用于答案引用。
- [ ] 1.4 同步请求级、流式及持久调查的响应序列化，检查旧字段和可选概览在有无命中时的响应样例。更新 `docs/agent.md` 的普通调查流程和接口说明。
- [ ] 1.5 运行 `uv run pytest tests/test_agent.py tests/test_agent_planning.py tests/test_agent_answer_review.py`，核对普通动作扩展不改变规划合同或复核的引用要求。

## 2. 持久化与恢复

- [ ] 2.1 更新运行状态、检查点与执行器，在 `tests/test_investigations.py` 验证已提交结果重放无需重复检索、未确认调用不重试、旧记录的可选字段可缺省、指纹冲突阻止恢复。
- [ ] 2.2 将概览和等待问题绑定，提交补充时从服务端保存对应顺序。测试“第二个”“所有”和需要补检的新条件，检查原文、复核上下文、证据编号与累计预算。
- [ ] 2.3 覆盖等待期间刷新、重启、幂等重试、过期提交、权限撤销与版本切换。配置隔离的 `ZHRAG_TEST_DATABASE_URL` 后运行 `uv run pytest tests/test_investigations.py tests/test_investigation_lifecycle.py tests/test_investigation_scope.py -rs`，记录跳过项。
- [ ] 2.4 更新 `docs/resumable-investigations.md`，用等待和提交后的实际合成响应核对当前概览、历史条目及旧调查恢复说明。

## 3. 工作台与交互回归

- [ ] 3.1 扩展 `frontend/src/lib/model.ts` 的结果和历史解析，补充新旧响应、无概览、等待切换与快照恢复测试，确认旧客户端所需字段仍存在。
- [ ] 3.2 更新 `InvestigationControls` 及请求级展示，验证概览先于单个问题，输入区可提交任意有效补充，追问不重复展示，历史轮次互不混淆，撤权后不残留内容。
- [ ] 3.3 更新合成演示、浏览器用例和 `docs/frontend.md`。复现能力引导后“直接帮我搜索口令相关内容”以及概览后“所有”两条路径，均不得再弹出选重点的问题。
- [ ] 3.4 在 `frontend` 运行 `npm test`、`npm run format:check`、`npm run build`、`npm run test:e2e`、`npm run test:persistence` 和相关 `npm run test:pilot` 用例，核对刷新、历史和提交状态。

## 4. 联合验证与外部验收

- [ ] 4.1 离线运行 `uv run pytest`、`uv run ruff check src tests scripts`、`uv run ruff format --check src tests scripts`、`uv run mypy` 及 `openspec validate --all --strict`，分开记录通过、跳过和未验证范围。
- [ ] 4.2 在授权的真实模型环境使用相同合成材料逐对复核 [调查场景](specs/agent-investigation/spec.md)。覆盖“查一下”与“直接查”、否定表达、无法补充、相同问题的不同历史，以及安全、诊断、大语言模型、动态口令、数据库五组多轮选择。逐项记录实际动作、是否多问或漏问、概览依据与最终引用，离线模拟结果不得代替语义验收。
- [ ] 4.3 对照相同配置下的首次可见结果延迟、模型与工具调用次数、预算终止和恢复后重复调用情况，记录差异及未解决风险，不提交语料或派生数据。

## Workflow follow-up

- 实现与验收完成后按[项目流程](../../../docs/development/openspec.md)归档，复查三项正式规格差异并再次严格校验。
- 功能交付时按项目流程完成本机部署验证、PR 与合并收尾，保留可恢复旧调查的版本。
