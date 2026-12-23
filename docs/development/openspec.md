# 使用 OpenSpec 维护需求

先核对 Git 分支、工作区和未归档变更，再从[文档导航](../index.md)找到当前规格和测试。修复与既有规格不符的实现时，可直接添加回归测试。新增或改变行为时按下列流程记录差异。

## 在仓库根目录运行

项目已初始化。以下 PowerShell 函数使用本次验证的 CLI 和临时 Node 版本，首次执行需要 npm 下载依赖。已安装相同版本 CLI 时可以直接使用 openspec。

```powershell
git status -sb
git log -5 --oneline
function Invoke-RagOpenSpec {
    npx.cmd --yes --package=node@22.22.0 --package=@fission-ai/openspec@2.4.1 openspec @args
}
Invoke-RagOpenSpec list
Invoke-RagOpenSpec list --specs
Invoke-RagOpenSpec validate --all --strict
```

## 一次行为变更

示例名仅说明命令用法。启动真实需求时换成描述该变更的英文短名。

```powershell
$name = 'add-search-filters'
Invoke-RagOpenSpec new change $name
Invoke-RagOpenSpec status --change $name
Invoke-RagOpenSpec instructions proposal --change $name
```

1. 在 `openspec/changes/<name>/proposal.md` 说明目标、影响范围与兼容性。复用已有能力目录名。
2. 按 status 列出的依赖依次查看 instructions，将上例中的 proposal 换为 design、specs、tasks。设计记录取舍，任务列出验证方法。长期架构决策另存 [ADR](../architecture/decisions/)。
3. 在变更内的 `specs/<能力>/spec.md` 写差异。使用 `## ADDED Requirements`、`## MODIFIED Requirements` 或 `## REMOVED Requirements`。修改时写出完整需求及保留的场景。正文使用中文，保留 SHALL、WHEN、THEN 和英文结构标题。
4. 实现、测试并记录未验证范围。更新相关操作说明，新能力补入[导航](../index.md)。检查严格校验结果与任务清单。
5. 完成后执行以下命令，复查正式规格差异和归档目录，再按 CLAUDE.md 执行提交前门禁。

```powershell
Invoke-RagOpenSpec validate --all --strict
Invoke-RagOpenSpec archive $name
Invoke-RagOpenSpec validate --all --strict
git status -sb
```

`docs/archive/` 只保留引入 OpenSpec 之前的材料。新变更由 CLI 归档至 `openspec/changes/archive/`。未启动的想法留在[路线图](../roadmap.md)。

## 功能修改与合并收尾

以下约束适用于每次功能修改，包括无需新建 OpenSpec 变更的修复。按顺序完成，不以测试通过代替本机部署更新。

1. 完成实现、规格与操作文档同步，跑完 CLAUDE.md 的提交前门禁；涉及工作台时还需通过前端单元测试、格式检查、生产构建和相关浏览器回归。
2. **测试通过后必须更新 `Start-EvidenceRAG.cmd` 对应的本机部署。** 当前入口位于 `D:\zhrag-data\deployment\Start-EvidenceRAG.cmd`，通过同目录的 `Start-EvidenceRAG.ps1` 启动固定版本。将本次验证过的源码和 `frontend/dist` 放入新的部署快照，更新启动入口及配套脚本引用的版本、参数和所需迁移；启动器接口未变时也要刷新其部署版本，确保双击入口运行的是本次功能。切换前检查活动任务并备份启动文件与数据库，保留上一版以便恢复。切换后验证 `/readyz`、`/workbench/` 及其静态资源、Web 和接入 worker，核对知识库生效版本及原件未被意外改变。本机快照、凭据、语料和派生产物不得提交。
3. 复查暂存区和差异，提交并创建以 `main` 为目标的 PR。等待本次提交的 CI 全部通过，再合并到 `main`。
4. **PR 合并到 `main` 后必须自动删除该 PR 的远端源分支。** 仓库启用 GitHub 的 `Automatically delete head branches`；命令行合并同时使用 `gh pr merge <编号> --merge --delete-branch`。确认 PR 已合并且远端源分支已不存在，再执行 `git fetch origin --prune`、同步本地 `main`。只清理已合并 PR 的源分支，保留仍有未合并工作的分支。

收尾记录应包含部署版本、测试结果、PR 地址和远端分支删除结果；部署使用 PR 提交号时，确认它与合并到 `main` 的文件树一致。

## 持续集成

[CI](../../.github/workflows/ci.yml) 在拉取请求和推送到 main 时运行独立的 OpenSpec 任务。它从仓库根目录执行 `validate --all --strict`，任何正式规格或活动变更校验失败都会令该任务失败。CLI 与 Node 版本和上面的本地命令保持一致。结构校验通过后，仍需运行相关行为测试。

[文档布局测试](../../tests/test_doc_layout.py)检查导航中的规格、相对链接、章节锚点和自动生成区。移动文件或改标题后可在仓库根目录运行 `uv run pytest tests/test_doc_layout.py`。调整自动生成区时同步检查对应的 `scripts/sync_*_docs.py` 和测试，评估结果只能由同步脚本更新。
