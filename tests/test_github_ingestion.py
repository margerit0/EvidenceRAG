"""Offline GitHub API contract and isolated PostgreSQL/Milvus publication."""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from zhrag.directory_ingestion import DirectoryIngestion, DirectoryPreparation
from zhrag.github_app import GitHubApp, GitHubError, GitHubScope, _app_jwt, _failure
from zhrag.github_ingestion import GitHubIngestion
from zhrag.identity import AccessDenied, IdentityStore
from zhrag.index_publication import DENSE_WIDTH, EMBEDDING_MODEL
from zhrag.ingest import git_blob_sha1
from zhrag.investigation_store import InvestigationStore
from zhrag.io_utils import staged_binary
from zhrag.library_imports import ImportErrorResponse, LibraryImports
from zhrag.library_releases import ReleaseRegistry
from zhrag.milvus_connections import MilvusConnection, MilvusConnections
from zhrag.service.document_view import document_view

if TYPE_CHECKING:
    from pathlib import Path

    from zhrag.identity import Principal
    from zhrag.postgres import Postgres

LIBRARY = "github-pilot"
SCOPE = GitHubScope(17, 44, "fixture-owner", "synthetic-docs", "pilot/sync", "handbook")
A, B = "a" * 32, "b" * 32


def _sha(name: str) -> str:
    return hashlib.sha1(name.encode(), usedforsecurity=False).hexdigest()


class FakeGitHub:
    def __init__(self) -> None:
        self.revoked = False
        self.head = ""
        self.calls: Counter[str] = Counter()
        self.blobs: dict[str, bytes] = {}
        self.refs: dict[str, str] = {}
        self.trees: dict[str, list[dict[str, Any]]] = {}
        self.break_once = ""
        self.truncated = ""

    def commit(self, name: str, files: dict[str, bytes]) -> str:
        def blob(path: str, raw: bytes, mode: str = "100644") -> dict[str, Any]:
            digest = git_blob_sha1(raw)
            self.blobs[digest] = raw
            return {"mode": mode, "type": "blob", "path": path, "sha": digest, "size": len(raw)}

        commit, root, selected, nested = map(
            _sha, (name, name + "root", name + "scope", name + "nested")
        )

        def tree(path: str, digest: str) -> dict[str, str]:
            return {"mode": "040000", "type": "tree", "path": path, "sha": digest}

        self.refs[commit] = root
        self.trees[root] = [
            tree("handbook", selected),
            blob("outside.md", b"Forbidden sibling."),
            blob("handbook-extra.md", b"Forbidden prefix match."),
        ]
        self.trees[selected] = [
            tree("nested", nested),
            blob("linked.md", b"../outside.md", "120000"),
            {"mode": "160000", "type": "commit", "path": "vendor", "sha": _sha("external")},
            blob("large.md", b"version https://git-lfs.github.com/spec/v1\noid sha256:synth\n"),
            *[blob(path, raw) for path, raw in files.items()],
        ]
        self.trees[nested] = [blob("例.md", b"# Nested\nOriginal nested scope.")]
        self.head = commit
        return commit

    def app(self) -> GitHubApp:
        return GitHubApp(lambda: "synthetic-app-jwt", transport=self.request)

    def request(self, path: str, token: str, body: dict[str, Any] | None) -> dict[str, Any]:
        self.calls[path] += 1
        if self.revoked:
            raise _failure(404, {}, token=body is not None)
        if path == self.break_once:
            self.break_once = ""
            raise GitHubError("github_network")
        if body is not None:
            assert path == "/app/installations/17/access_tokens"
            assert token == "synthetic-app-jwt"
            assert body == {"repository_ids": [44], "permissions": {"contents": "read"}}
            return {
                "token": "synthetic-read-token",
                "permissions": {"contents": "read", "metadata": "read"},
                "repositories": [{"id": 44}],
                "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            }
        assert token == "synthetic-read-token"
        assert path.startswith(SCOPE.endpoint)
        subpath = path.removeprefix(SCOPE.endpoint)
        if subpath in {"", "/git/ref/heads/pilot/sync"}:
            return (
                {"id": 44}
                if not subpath
                else {
                    "ref": "refs/heads/pilot/sync",
                    "object": {"type": "commit", "sha": self.head},
                }
            )
        if subpath.startswith("/git/commits/"):
            commit = subpath.rsplit("/", 1)[1]
            return {"sha": commit, "tree": {"sha": self.refs[commit]}}
        if subpath.startswith("/git/trees/"):
            sha = subpath.rsplit("/", 1)[1].removesuffix("?recursive=1")
            if subpath.endswith("?recursive=1") or sha == self.truncated:
                # An intentionally wrong partial entry must never reach the download phase.
                return {"sha": sha, "truncated": True, "tree": [{"path": "outside.md"}]}
            return {"sha": sha, "truncated": False, "tree": self.trees[sha]}
        assert subpath.startswith("/git/blobs/")
        sha = subpath.rsplit("/", 1)[1]
        return {
            "sha": sha,
            "encoding": "base64",
            "content": base64.b64encode(self.blobs[sha]).decode(),
        }


def _actor(db: Postgres) -> tuple[IdentityStore, Principal]:
    identity = IdentityStore(db)
    identity.create_library(LIBRARY, "GitHub private trial")
    identity.create_account("github-admin", "synthetic-github-password", admin=True)
    token = identity.sign_in("github-admin", "synthetic-github-password", "github-test")
    actor = identity.authenticate(token)
    assert actor
    with db.transaction() as connection:
        connection.execute("INSERT INTO library_members VALUES (%s,%s)", (actor.id, LIBRARY))
    return identity, actor


def _due(db: Postgres) -> None:
    with db.transaction() as connection:
        connection.execute(
            """UPDATE github_sources SET next_check=clock_timestamp()-interval '1 second'
            WHERE NOT isolated"""
        )


def _current(directory: DirectoryIngestion, actor: Principal, source: str) -> dict[str, Any]:
    return next(
        item for item in directory.catalog(actor, LIBRARY)["github"] if item["source_id"] == source
    )


def _parse(directory: DirectoryIngestion) -> None:
    while directory.process_next():
        pass


def test_resume_pin_tree_and_polling(pg_database: Postgres, tmp_path: Path) -> None:  # noqa: PLR0915
    identity, actor = _actor(pg_database)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    remote = FakeGitHub()
    worker = GitHubIngestion(directory, remote.app())
    first = remote.commit(
        "first",
        {
            "A.md": b"# Old A\nOriginal.",
            "a.md": b"# Small a\nKeep case.",
            "z.md": b"# Z\nResume here.",
        },
    )
    worker.create(actor, LIBRARY, A, "Synthetic Git", SCOPE, interval=60)
    # Persist the pinned SHA even when the non-recursive fallback is incomplete.
    remote.truncated = _sha("firstnested")
    assert worker.process_next()
    first_status = _current(directory, actor, A)
    assert first_status["captured_commit"] is None
    assert first_status["error"] == "github_tree_incomplete"
    assert first_status["pending_commit"] == first
    remote.truncated = ""
    first_blob = SCOPE.endpoint + "/git/blobs/" + git_blob_sha1(b"# Old A\nOriginal.")
    last_blob = SCOPE.endpoint + "/git/blobs/" + git_blob_sha1(b"# Z\nResume here.")
    remote.break_once = last_blob
    _due(pg_database)
    assert worker.process_next()
    assert _current(directory, actor, A)["error"] == "github_network"
    assert not directory.process_next()
    # Emulate both a lost worker and an unrelated (non-descendant) branch head.
    force = remote.commit(
        "force-push", {"a.md": b"# Updated a\nNew body.", "new.md": b"# New file\nNew."}
    )
    with pg_database.transaction() as db:
        db.execute("UPDATE github_sources SET lease_until=clock_timestamp()-interval '1 second'")
    _due(pg_database)
    worker = GitHubIngestion(directory, remote.app())
    assert worker.process_next()
    assert remote.calls[first_blob] == 1 and remote.calls[last_blob] == 2
    snapshot = _current(directory, actor, A)
    assert snapshot["captured_commit"] == first
    assert snapshot["last_checked"] is not None
    _parse(directory)
    files = directory.status(actor, LIBRARY, snapshot["batch"])
    assert {item["path"] for item in files["files"]} == {"A.md", "a.md", "z.md", "nested/例.md"}
    assert {item["reason"] for item in files["remote_skipped"]} == {"symlink", "submodule", "lfs"}
    assert all(item["status"] == "ready" for item in files["files"])
    assert remote.calls[SCOPE.endpoint + "/git/blobs/" + git_blob_sha1(b"Forbidden sibling.")] == 0
    assert remote.calls[SCOPE.endpoint + "/git/blobs/" + git_blob_sha1(b"../outside.md")] == 0
    assert not worker.process_next()
    _due(pg_database)
    assert worker.process_next()
    assert _current(directory, actor, A)["captured_commit"] == force
    remote.revoked = True
    _due(pg_database)
    assert worker.process_next()
    assert _current(directory, actor, A)["isolated"]
    with pytest.raises(AccessDenied):
        identity.authorize(actor, LIBRARY)
    with pytest.raises(AccessDenied):
        directory.original(actor, LIBRARY, snapshot["batch"], 0)
    with pytest.raises(ImportErrorResponse, match="github_access_unverified"):
        worker.command(actor, LIBRARY, A, "restore")
    remote.revoked = False
    worker.command(actor, LIBRARY, A, "sync")
    assert worker.process_next()
    assert _current(directory, actor, A)["access_rechecked"]
    with pytest.raises(AccessDenied):
        identity.authorize(actor, LIBRARY)
    worker.command(actor, LIBRARY, A, "restore")
    identity.authorize(actor, LIBRARY)


def test_github_publish_rebase_rollback_and_revocation(  # noqa: PLR0915
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("milvus_lite")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    identity, actor = _actor(pg_database)
    registry = ReleaseRegistry(pg_database)
    directory = DirectoryIngestion(registry, tmp_path / "originals")
    remote = FakeGitHub()
    worker = GitHubIngestion(directory, remote.app())
    original = b"# Policy\nCurrent value 41."
    first = remote.commit("first", {"policy.md": original, "remove.md": b"# Old\nRemoved later."})
    worker.create(actor, LIBRARY, A, "First", SCOPE, interval=60)
    worker.create(actor, LIBRARY, B, "Second", SCOPE, interval=60)
    assert worker.process_next() and worker.process_next() and not worker.process_next()
    _parse(directory)
    locator = str(tmp_path / "isolated.db")
    entered, unblock = Event(), Event()

    class Embedder:
        config = SimpleNamespace(model=EMBEDDING_MODEL)

        def embed_all(self, texts: list[str]) -> list[list[float]]:
            entered.set()
            assert unblock.wait(timeout=15)
            return [[1.0, *([0.0] * (DENSE_WIDTH - 1))] for _ in texts]

    imports = LibraryImports(
        registry,
        MilvusConnections({}),
        locator,
        MilvusConnection(locator),
        Embedder(),  # type: ignore[arg-type]
    )

    def change(source: str, generation: int) -> DirectoryPreparation:
        batch = _current(directory, actor, source)["batch"]
        status = directory.status(actor, LIBRARY, batch)
        return directory.preparation(
            actor,
            LIBRARY,
            batch,
            generation,
            skip_failed=False,
            remove=[item["id"] for item in status["removals"]],
        )

    def prepare(batch: DirectoryPreparation, generation: int) -> None:
        imports.prepare_directory(
            actor,
            LIBRARY,
            batch.version,
            generation,
            plans=batch.plans,
            removing=batch.removing,
            skipped=batch.skipped,
            github_batch=batch.github_batch,
        )

    left, right = change(A, 0), change(B, 0)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(prepare, left, 0)
        try:
            assert entered.wait(timeout=15)
            with pytest.raises(ImportErrorResponse, match="import_busy"):
                prepare(right, 0)
        finally:
            unblock.set()
        future.result(timeout=45)
    prepare(right, 0)
    published = imports.publish(actor, LIBRARY, left.version)
    with pytest.raises(ImportErrorResponse, match="stale_library_release"):
        imports.publish(actor, LIBRARY, right.version)
    right = change(B, published.generation)
    prepare(right, published.generation)
    both = imports.publish(actor, LIBRARY, right.version)
    assert _current(directory, actor, A)["published_commit"] == first
    assert _current(directory, actor, B)["published_commit"] == first
    before = registry.get(LIBRARY, right.version).artifacts()[0].documents
    assert len(before) == 6
    second = remote.commit(
        "force", {"policy.md": b"# Policy\nUpdated value 62.", "new.md": b"# New\nAdded."}
    )
    worker.command(actor, LIBRARY, A, "sync")
    assert worker.process_next()
    _parse(directory)
    update = change(A, both.generation)
    status = directory.status(actor, LIBRARY, update.github_batch)
    assert {item["path"]: item["changes"] for item in status["files"]} == {
        "policy.md": "updated",
        "new.md": "added",
        "nested/例.md": "unchanged",
    }
    assert [item["name"] for item in status["removals"]] == ["First/remove.md"]
    prepare(update, both.generation)
    latest = imports.publish(actor, LIBRARY, update.version)
    assert latest.version == update.version
    assert _current(directory, actor, A)["published_commit"] == second
    assert _current(directory, actor, B)["published_commit"] == first
    run = InvestigationStore(pg_database)
    run_id = run.create(
        "m3-investigation",
        "test query",
        "offline",
        created_by=actor.id,
        library_id=LIBRARY,
        profile="offline",
        snapshot="synthetic",
        settings={},
        checkpoint={"phase": "queued"},
    )
    target = f"directory-{A}:policy.md"
    row = directory.cited_file(LIBRARY, right.version, target, before[target]["chunk_ids"][0])
    assert row and directory.read_original(row) == original
    assert f"/blob/{first}/handbook/policy.md" in document_view(row, "./original").body.decode()
    rolled_back = imports.rollback(actor, LIBRARY, latest, "github-rollback")
    assert rolled_back.version == right.version
    assert _current(directory, actor, A)["published_commit"] == first
    identity.create_library("unrelated", "Unrelated", all_users=True)
    remote.revoked = True
    worker.command(actor, LIBRARY, A, "sync")
    assert worker.process_next()
    assert imports.status(actor, LIBRARY)["documents"] == []
    assert run.list_runs(actor) == []
    assert run.get(run_id)["status"] == "paused"
    with pytest.raises(AccessDenied):
        run.snapshot(run_id, actor=actor)
    with pytest.raises(AccessDenied):
        run.event_page(actor, run_id, 0)
    identity.authorize(actor, "unrelated")
    with pytest.raises(AccessDenied):
        directory.cited_file(LIBRARY, right.version, target, before[target]["chunk_ids"][0])
    with pytest.raises(AccessDenied):
        imports.rollback(actor, LIBRARY, rolled_back, "blocked-rollback")
    with pytest.raises(AccessDenied):
        imports.publish(actor, LIBRARY, update.version)
    assert registry.active(LIBRARY) == rolled_back
    assert LIBRARY not in {item["id"] for item in identity.visible_libraries(actor)}


def test_rate_limit_does_not_masquerade_as_revocation() -> None:
    rate_limit = _failure(403, {"X-RateLimit-Remaining": "0", "Retry-After": "7"}, token=False)
    assert not rate_limit.isolate and rate_limit.retry == 7
    assert _failure(403, {}, token=False).isolate
    assert _failure(404, {}, token=True).isolate
    assert not _failure(503, {}, token=False).isolate


def test_jwt_signed_with_ephemeral_key(tmp_path: Path) -> None:
    openssl = os.environ.get("ZHRAG_PILOT_OPENSSL") or shutil.which("openssl")
    if not openssl:
        pytest.skip("set ZHRAG_PILOT_OPENSSL for the real App JWT signature check")
    key, public = tmp_path / "private.pem", tmp_path / "public.pem"
    subprocess.run(
        [openssl, "genpkey", "-algorithm", "RSA", "-out", str(key)], check=True, capture_output=True
    )
    subprocess.run(
        [openssl, "pkey", "-in", str(key), "-pubout", "-out", str(public)],
        check=True,
        capture_output=True,
    )
    header, claims, signature = _app_jwt("17", str(key), openssl).split(".")
    with staged_binary(tmp_path) as (sig, stream):
        stream.write(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)))
        stream.flush()
        subprocess.run(
            [openssl, "dgst", "-sha256", "-verify", str(public), "-signature", str(sig)],
            input=f"{header}.{claims}".encode(),
            check=True,
            capture_output=True,
        )
