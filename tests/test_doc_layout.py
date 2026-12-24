from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from urllib.parse import unquote

import pytest

from zhrag.io_utils import read_text

ROOT = Path(__file__).resolve().parent.parent
ARTIFACT_MARKERS = {
    "sync_tidb_eval_docs": "TIDB-LOCAL-ARTIFACTS",
    "sync_h_hybrid_mrl1024_docs": "H-HYBRID-MRL1024-ARTIFACT",
    "sync_m8_docs": "M8-LOCAL-ARTIFACTS",
    "sync_tidb_chunk_sweep_docs": "M7-CHUNK-SWEEP",
}
DETAIL_ONLY = (
    "sync_h_hybrid_mrl1024_docs",
    "sync_tidb_chunk_sweep_docs",
    "sync_m9a_docs",
    "sync_m9b_docs",
    "sync_m9b_results_docs",
)
SYNCHRONIZERS = (
    *DETAIL_ONLY,
    "sync_tidb_eval_docs",
    "sync_m8_docs",
    "sync_quality_gate_docs",
    "sync_ablation_docs",
)


def _runner(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"layout_{name}", ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _required_args(name: str) -> list[str]:
    return ["--run-id", "synthetic-run"] if name == "sync_m9b_results_docs" else []


@pytest.mark.parametrize("name", SYNCHRONIZERS)
def test_default_doc_targets_and_shared_lock_root(name: str, tmp_path: Path) -> None:
    runner = _runner(name)
    args = runner._parse_args(_required_args(name))
    assert args.repo_root == ROOT
    assert runner.DOCS_LOCK == ".docs.lock"
    if name != "sync_quality_gate_docs":
        assert args.evaluation == ROOT / "docs" / "evaluation.md"
    if name not in DETAIL_ONLY:
        assert args.readme == ROOT / "README.md"
    relocated = runner._parse_args([*_required_args(name), "--repo-root", str(tmp_path)])
    assert relocated.repo_root == tmp_path


@pytest.mark.parametrize(("name", "marker"), ARTIFACT_MARKERS.items())
def test_local_artifact_targets(name: str, marker: str, tmp_path: Path) -> None:
    runner = _runner(name)
    target = ROOT / "docs/development/local-artifacts.md"
    assert runner._parse_args([]).local_artifacts == target
    custom = tmp_path / "custom.md"
    assert runner._parse_args(["--claude-context", str(custom)]).local_artifacts == custom
    content = read_text(target)
    guide = read_text(ROOT / "CLAUDE.md")
    start, end = f"<!-- BEGIN {marker} -->", f"<!-- END {marker} -->"
    assert content.count(start) == content.count(end) == 1
    assert content.index(start) < content.index(end)
    assert start not in guide and end not in guide


@pytest.mark.parametrize("name", DETAIL_ONLY)
def test_legacy_argument_alias_selects_only_the_detailed_doc(name: str, tmp_path: Path) -> None:
    runner = _runner(name)
    output = tmp_path / "nested" / "details.md"
    args = runner._parse_args(
        [*_required_args(name), "--readme", str(output), "--repo-root", str(tmp_path)]
    )
    assert args.evaluation == output
    assert args.repo_root == tmp_path
    assert not hasattr(args, "readme")


def test_readme_keeps_summary_regions_and_three_balanced_diagrams() -> None:
    readme = read_text(ROOT / "README.md")
    evaluation = read_text(ROOT / "docs" / "evaluation.md")
    for marker in ("TIDB-EVAL-SUMMARY", "M8-README-HEADLINE", "QUALITY-GATE-STATUS"):
        assert readme.count(f"<!-- BEGIN {marker} -->") == 1
        assert readme.count(f"<!-- END {marker} -->") == 1
        assert f"<!-- BEGIN {marker} -->" not in evaluation
    for marker in (
        "TIDB-EVAL-STATUS",
        "TIDB-EVAL-EVIDENCE",
        "M8-SERVICE-BENCHMARK",
        "M7-CHUNK-SWEEP",
        "H-HYBRID-MRL1024-EVIDENCE",
        "M9A-GENERATION-METRICS",
        "M9B-GENERATION-STATUS",
    ):
        assert f"<!-- BEGIN {marker} -->" not in readme
        assert evaluation.count(f"<!-- BEGIN {marker} -->") == 1
        assert evaluation.count(f"<!-- END {marker} -->") == 1
    assert readme.count("```mermaid\n") == 3
    assert sum(line.startswith("```") for line in readme.splitlines()) % 2 == 0
    assert "docs/README.legacy.md" not in readme
    for doc in (readme, evaluation):
        assert doc.count("<!-- BEGIN ABLATION-SUMMARY -->") == 1
        assert doc.count("<!-- END ABLATION-SUMMARY -->") == 1


def test_local_snapshot_has_an_explicit_ignore_rule() -> None:
    assert "/docs/README.legacy.md" in read_text(ROOT / ".gitignore").splitlines()


@pytest.mark.parametrize("relative_path", ["README.md", "docs/evaluation.md", "CLAUDE.md"])
def test_public_navigation_does_not_require_the_local_snapshot(relative_path: str) -> None:
    assert "README.legacy.md" not in read_text(ROOT / relative_path)


def test_architecture_retains_generated_regions() -> None:
    architecture = read_text(ROOT / "docs/architecture-decision.md")
    for marker in (
        "TIDB-CORPUS-EVAL-STATUS",
        "H-HYBRID-MRL1024-STATUS",
        "M9A-GENERATION-METRICS",
        "M9B-GENERATION-STATUS",
        "M3-TIDB-EVAL-STATUS",
        "H-HYBRID-MRL1024-M4",
        "M7-CHUNK-SWEEP",
        "M8-ROADMAP",
        "M9B-GENERATION-ROADMAP",
        "M8-STATUS",
        "M8-RESUME-EVIDENCE",
        "M8-RESUME-PERFORMANCE",
        "H-HYBRID-MRL1024-CHECKLIST",
        "M8-CHECKLIST",
    ):
        assert architecture.count(f"<!-- BEGIN {marker} -->") == 1
        assert architecture.count(f"<!-- END {marker} -->") == 1
        assert architecture.index(f"<!-- BEGIN {marker} -->") < architecture.index(
            f"<!-- END {marker} -->"
        )
    assert "客户端 exact RRF" in architecture
    assert "§13" in architecture


def test_spec_navigation() -> None:
    index = ROOT / "docs/index.md"
    navigation = read_text(index)
    specs = sorted((ROOT / "openspec/specs").glob("*/spec.md"))
    assert specs
    for spec in specs:
        assert f"](../{spec.relative_to(ROOT).as_posix()})" in navigation


def _markdown_anchors(page: Path) -> set[str]:
    """Simple headings and explicit anchors used by the project documentation."""
    content = read_text(page)
    headings = re.findall(r"^#{1,6} (.+)$", content, flags=re.MULTILINE)
    anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
    anchors.update(re.findall(r'<a id="([^"]+)">', content))
    return anchors


def test_documentation_links_survive_moves() -> None:
    docs = ROOT / "docs"
    pages = [
        ROOT / "README.md",
        ROOT / "AGENTS.md",
        ROOT / "CLAUDE.md",
        *(p for p in docs.glob("*.md") if p.name != "README.legacy.md"),
        *(docs / "architecture").rglob("*.md"),
        *(docs / "development").glob("*.md"),
        *(docs / "archive").glob("*.md"),
        *(ROOT / "openspec/specs").glob("*/spec.md"),
    ]
    for page in pages:
        for link in re.findall(r"\]\(([^)\s]+)\)", read_text(page)):
            if "://" in link:
                continue
            path, _, fragment = link.partition("#")
            target = page.parent / unquote(path) if path else page
            assert target.exists(), f"{page} links to missing {link}"
            if fragment and target.suffix == ".md":
                assert unquote(fragment) in _markdown_anchors(target), f"{page} links to {link}"
