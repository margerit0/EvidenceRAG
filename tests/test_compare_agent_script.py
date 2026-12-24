from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from test_agent import ABSTAIN, SEARCH, make_agent
from zhrag.eval.agent_tasks import draft_tasks
from zhrag.io_utils import read_json, read_jsonl, write_jsonl

ROOT = Path(__file__).resolve().parent.parent


def load_script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, ModuleType, Path]:
    task_script = load_script("agent_tasks")
    monkeypatch.setattr(task_script, "ROOT", tmp_path)
    monkeypatch.setattr(task_script, "TASKS_ROOT", tmp_path / "indexes" / "agent_eval")
    monkeypatch.setitem(sys.modules, "agent_tasks", task_script)
    compare = load_script("compare_agent")
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    path = task_script.TASKS_ROOT / "v1" / "tasks.jsonl"
    write_jsonl(path, draft_tasks())
    return compare, task_script, path


@pytest.mark.parametrize("reasoning_effort", ["low", "high"])
@pytest.mark.parametrize("retries", [0, 9])
def test_dry_run_never_imports_service_or_providers(
    cli: tuple[ModuleType, ModuleType, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    reasoning_effort: str,
    retries: int,
) -> None:
    compare, _, path = cli
    monkeypatch.setitem(sys.modules, "serve", None)
    assert (
        compare.main(
            [
                "--tasks",
                str(path),
                "--allow-drafts",
                "--generation-reasoning-effort",
                reasoning_effort,
                *(["--generation-retries", str(retries)] if retries else []),
            ]
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert plan["provider_calls_enabled"] is False and plan["trial_count"] == 9
    assert plan["selection"]["reviewed_count"] == 0
    assert plan["generation"]["reasoning_effort"] == reasoning_effort
    assert plan["generation"]["max_retries"] == retries
    assert "stream" not in plan["generation"]
    assert plan["agent_budgets"]["review_answers"] is False
    assert plan["agent_budgets"]["plan_investigation"] is False


def test_review_plan_is_explicit_without_provider_imports(
    cli: tuple[ModuleType, ModuleType, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    compare, _, path = cli
    monkeypatch.setitem(sys.modules, "serve", None)
    assert compare.main(["--tasks", str(path), "--allow-drafts", "--agent-review-answers"]) == 0
    assert json.loads(capsys.readouterr().out)["agent_budgets"]["review_answers"] is True


def test_investigation_plan_is_explicit_and_offline(
    cli: tuple[ModuleType, ModuleType, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    compare, _, path = cli
    monkeypatch.setitem(sys.modules, "serve", None)
    assert (
        compare.main(
            [
                "--tasks",
                str(path),
                "--allow-drafts",
                "--agent-plan-investigation",
                "--generation-stream",
            ]
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert plan["generation"]["stream"] is True
    budgets = plan["agent_budgets"]
    assert budgets["plan_investigation"] is True and budgets["review_answers"] is False


def test_invalid_reasoning_effort_rejected_before_service_composition(
    cli: tuple[ModuleType, ModuleType, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    compare, _, path = cli
    monkeypatch.setitem(sys.modules, "serve", None)
    with pytest.raises(SystemExit) as exc:
        compare.main(
            ["--tasks", str(path), "--allow-drafts", "--generation-reasoning-effort", "invalid"]
        )
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--allow-drafts", "--split", "test"],
        ["--allow-drafts", "--limit", "0"],
        ["--allow-drafts", "--methods", "single_rag", "single_rag"],
        ["--allow-drafts", "--run"],
        ["--allow-drafts", "--run", "--run-id", "con"],
        ["--allow-drafts", "--max-steps", "0"],
        ["--allow-drafts", "--max-seconds", "nan"],
        ["--allow-drafts", "--generation-timeout", "0"],
        ["--allow-drafts", "--generation-max-tokens", "99999"],
        ["--allow-drafts", "--generation-retries", "-1"],
        ["--allow-drafts", "--generation-retries", "10"],
    ],
)
def test_invalid_plan_fails_before_service_composition(
    cli: tuple[ModuleType, ModuleType, Path], monkeypatch: pytest.MonkeyPatch, options: list[str]
) -> None:
    compare, _, path = cli
    monkeypatch.setitem(sys.modules, "serve", None)
    assert compare.main(["--tasks", str(path), *options]) == 1


def test_task_initializer_never_overwrites_review_work(
    cli: tuple[ModuleType, ModuleType, Path],
) -> None:
    _, tasks, path = cli
    original = list(read_jsonl(path))
    assert tasks.main(["--initialize", "--tasks", str(path)]) == 1
    assert list(read_jsonl(path)) == original
    assert tasks.main(["--tasks", str(path), "--require-reviewed"]) == 1
    with pytest.raises(ValueError):
        tasks._local_path(tasks.ROOT / "public.jsonl")


@pytest.mark.parametrize("no_output_cap", [False, True])
@pytest.mark.parametrize("retries", [2, 9])
def test_private_trials_written_with_pending_review_and_no_overwrite(
    cli: tuple[ModuleType, ModuleType, Path],
    monkeypatch: pytest.MonkeyPatch,
    no_output_cap: bool,
    retries: int,
) -> None:
    compare, _, path = cli
    agent, _ = make_agent(SEARCH, ABSTAIN)
    closed: list[bool] = []
    service_argv: list[list[str]] = []
    loopback: list[bool] = []
    store = SimpleNamespace(close=lambda: closed.append(True))
    state = SimpleNamespace(collection_name="synthetic", sparse_fingerprint="a" * 64)

    def parse_args(argv: list[str]) -> SimpleNamespace:
        service_argv.append(list(argv))
        return SimpleNamespace(artifacts=path.parent, uri="synthetic", alias="test")

    def milvus_store(_config: object) -> SimpleNamespace:
        assert loopback == [True], "loopback NO_PROXY must be set before Milvus connects"
        return store

    service = SimpleNamespace(
        _direct_loopback=lambda: loopback.append(True),
        _parse_args=parse_args,
        _load_published_artifacts=lambda _path: (state, None),
        MilvusStore=milvus_store,
        MilvusConfig=lambda **_kwargs: None,
        DENSE_WIDTH=2,
        _build_retriever=lambda *_args, **_kwargs: (agent.retriever, None),
        _build_agent=lambda *_args, **_kwargs: agent,
    )
    monkeypatch.setitem(sys.modules, "serve", service)
    args = [
        "--tasks",
        str(path),
        "--allow-drafts",
        "--run",
        "--run-id",
        "synthetic-run",
        "--limit",
        "1",
        "--methods",
        "document_agent",
        "--generation-retries",
        str(retries),
        "--generation-reasoning-effort",
        "high",
        "--agent-review-answers",
        "--agent-plan-investigation",
        "--generation-stream",
    ]
    if no_output_cap:
        args.append("--generation-no-token-limit")
    assert compare.main(args) == 0
    run = compare.ROOT / "indexes/agent_eval/runs/synthetic-run"
    manifest = read_json(run / "manifest.json")
    assert manifest["complete"] is True and manifest["human_review_required"] is True
    assert manifest["generation"]["max_retries"] == retries
    assert manifest["generation"]["stream"] is True
    assert "--generation-stream" in service_argv[0]
    assert manifest["generation"]["reasoning_effort"] == "high"
    assert manifest["generation"]["max_output_tokens"] == (None if no_output_cap else 4096)
    if no_output_cap:
        assert "--generation-no-token-limit" in service_argv[0]
        assert "--generation-max-tokens" not in service_argv[0]
    else:
        assert service_argv[0][service_argv[0].index("--generation-max-tokens") + 1] == "4096"
    assert manifest["agent_budgets"]["review_answers"] is True
    assert manifest["agent_budgets"]["plan_investigation"] is True
    assert "--agent-plan-investigation" in service_argv[0]
    assert "--agent-review-answers" in service_argv[0]
    assert service_argv[0][service_argv[0].index("--agent-generation-retries") + 1] == str(retries)
    assert service_argv[0][service_argv[0].index("--generation-reasoning-effort") + 1] == "high"
    trials = list(read_jsonl(run / "trials.jsonl"))
    assert len(trials) == 1 and trials[0]["review"]["task_success"] is None
    assert not trials[0]["review"]["reviewed"] and closed == [True]
    assert compare.main(args) == 1
    assert len(list(read_jsonl(run / "trials.jsonl"))) == 1
