"""Offline regressions for immutable document reads and rollback comparisons."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from html import unescape
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from zhrag.identity import AccessDenied, Principal
from zhrag.library_documents import LibraryDocuments
from zhrag.library_imports import ImportErrorResponse
from zhrag.library_releases import ReleaseState
from zhrag.service.document_view import document_view
from zhrag.service.library_documents import install_library_documents
from zhrag.service.library_imports import install_library_imports
from zhrag.store import Passage

ADMIN = Principal("synthetic-admin", "admin", True, "synthetic-token")
CURRENT = ReleaseState("v2", "v1", 2)
LIBRARY = "synthetic"
DOCUMENT = "upload:制度.md"


@dataclass
class Case:
    reader: LibraryDocuments
    registry: Any
    connections: Any
    entries: dict[str, dict[str, dict[str, Any]]]
    passages: dict[str, dict[str, Passage]]
    state: dict[str, Any]
    fetches: list[tuple[str, tuple[str, ...]]]


def _entry(name: str, digest: str, ids: list[str]) -> dict[str, Any]:
    return {"name": name, "document_sha256": digest * 64, "chunk_ids": ids}


@pytest.fixture
def case(monkeypatch: pytest.MonkeyPatch) -> Case:
    entries = {
        "v2": {DOCUMENT: _entry("制度.md", "a", ["new-1", "new-0"])},
        "v1": {DOCUMENT: _entry("制度.md", "b", ["old-0"])},
    }
    passages = {
        "v2": {
            f"new-{index}": Passage(f"new-{index}", text, DOCUMENT, "a" * 64, index)
            for index, text in enumerate(["新版第一段。", "新版最后一段。"])
        },
        "v1": {"old-0": Passage("old-0", "旧版完整正文。", DOCUMENT, "b" * 64, 0)},
    }
    state: dict[str, Any] = {
        "current": CURRENT,
        "denied": False,
        "isolated": False,
        "loaded_versions": {"v2"},
        "loads": [],
    }
    fetches: list[tuple[str, tuple[str, ...]]] = []

    @contextmanager
    def transaction() -> Iterator[None]:
        yield

    def authorize(_db: Any, actor: Principal, _library: str) -> None:
        if not actor.is_admin or state["denied"]:
            raise AccessDenied()

    def available(_db: Any, _library: str) -> None:
        if state["isolated"]:
            raise AccessDenied("library")

    class Store:
        def __init__(self, version: str):
            self.version = version

        def __enter__(self) -> Store:
            return self

        def __exit__(self, *_args: Any) -> None:
            pass

        def load_existing_collection(self) -> None:
            state["loads"].append(self.version)
            state["loaded_versions"].add(self.version)

        def fetch(self, ids: Sequence[str]) -> list[Passage]:
            if self.version not in state["loaded_versions"]:
                raise RuntimeError("synthetic collection is released; call load() before reading")
            fetches.append((self.version, tuple(ids)))
            if state.get("during_fetch"):
                state["during_fetch"]()
            return [passages[self.version][key] for key in ids if key in passages[self.version]]

    registry = SimpleNamespace(
        database=SimpleNamespace(transaction=transaction),
        _state=lambda _db, _library: state["current"],
        find=lambda library, version: (
            SimpleNamespace(
                uri=version,
                collection=version,
                artifacts=lambda: (SimpleNamespace(documents=entries[version]), None),
            )
            if library == LIBRARY and version in entries
            else None
        ),
    )
    connections = SimpleNamespace(resolve=lambda uri: SimpleNamespace(config=lambda *_args: uri))
    monkeypatch.setattr("zhrag.library_documents.MilvusStore", Store)
    monkeypatch.setattr("zhrag.library_documents.require_ingestion_access", authorize)
    monkeypatch.setattr("zhrag.library_documents.require_library_available", available)
    return Case(
        LibraryDocuments(registry, connections),
        registry,
        connections,
        entries,
        passages,
        state,
        fetches,
    )


def test_complete_content_is_ordered_and_pinned_to_requested_version(case: Case) -> None:
    new = case.reader.content(ADMIN, LIBRARY, "v2", DOCUMENT)
    old = case.reader.content(ADMIN, LIBRARY, "v1", DOCUMENT)
    assert [chunk["text"] for chunk in new["chunks"]] == ["新版第一段。", "新版最后一段。"]
    assert [chunk["ordinal"] for chunk in new["chunks"]] == [0, 1]
    assert old["version"] == "v1"
    assert old["chunks"][0]["text"] == "旧版完整正文。"
    assert case.state["current"] == CURRENT


def test_released_previous_version_is_loaded_on_each_content_read(case: Case) -> None:
    for _ in range(2):
        case.state["loaded_versions"].discard("v1")
        result = case.reader.content(ADMIN, LIBRARY, "v1", DOCUMENT)
        assert result["chunks"][0]["text"] == "旧版完整正文。"
        assert result["version"] == "v1"
    assert case.state["loads"] == ["v1", "v1"]
    assert case.state["current"] == CURRENT


def test_rollback_preview_loads_released_versions_before_reading_legacy_titles(case: Case) -> None:
    case.state["loaded_versions"].clear()
    for entries in case.entries.values():
        del entries[DOCUMENT]["name"]
    result = case.reader.rollback_preview(ADMIN, LIBRARY, CURRENT)
    assert result["files"][0]["id"] == DOCUMENT
    assert result["files"][0]["action"] == "updated"
    assert case.state["loads"] == ["v2", "v1"]
    assert {version for version, _ in case.fetches} == {"v2", "v1"}
    assert case.state["current"] == CURRENT


def test_content_fetches_all_batches_and_uses_legacy_title(case: Case) -> None:
    ids = [f"chunk-{index}" for index in range(260)]
    case.entries["v2"][DOCUMENT] = _entry("制度.md", "a", ids)
    del case.entries["v2"][DOCUMENT]["name"]
    case.passages["v2"] = {
        key: Passage(key, f"第 {index} 段", DOCUMENT, "a" * 64, index, {"title": "原文件名.md"})
        for index, key in enumerate(ids)
    }
    result = case.reader.content(ADMIN, LIBRARY, "v2", DOCUMENT)
    assert result["name"] == "原文件名.md"
    assert len(result["chunks"]) == 260
    assert result["chunks"][-1]["text"] == "第 259 段"
    assert [len(ids) for _, ids in case.fetches] == [128, 128, 4]


@pytest.mark.parametrize("damage", ["missing", "source", "digest", "ordinal", "duplicate"])
def test_incomplete_or_mismatched_passages_are_not_empty_content(case: Case, damage: str) -> None:
    passage = case.passages["v2"]["new-0"]
    if damage == "missing":
        del case.passages["v2"]["new-0"]
    elif damage == "duplicate":
        case.entries["v2"][DOCUMENT]["chunk_ids"] = ["new-0", "new-0"]
    else:
        change = {
            "source": {"source_key": "upload:另一份.md"},
            "digest": {"document_sha256": "c" * 64},
            "ordinal": {"ordinal": 3},
        }
        case.passages["v2"]["new-0"] = replace(passage, **change[damage])
    with pytest.raises(ImportErrorResponse, match="document_content_unavailable") as error:
        case.reader.content(ADMIN, LIBRARY, "v2", DOCUMENT)
    assert error.value.status == 503
    assert error.value.details["version"] == "v2"
    assert error.value.details["document_id"] == DOCUMENT
    assert (
        error.value.details["reason"]
        == {
            "missing": "missing_chunks",
            "source": "source_mismatch",
            "digest": "digest_mismatch",
            "ordinal": "ordinal_mismatch",
            "duplicate": "invalid_chunk_manifest",
        }[damage]
    )


def test_document_content_accepts_complete_fetches_in_different_order(case: Case) -> None:
    original = case.reader._store

    def reversed_store(release):
        source = original(release)
        fetch = source.fetch
        source.fetch = lambda ids: list(reversed(fetch(ids)))
        return source

    case.reader._store = reversed_store
    result = case.reader.content(ADMIN, LIBRARY, "v2", DOCUMENT)
    assert [chunk["ordinal"] for chunk in result["chunks"]] == [0, 1]


@pytest.mark.parametrize("stage", ["connect", "load"])
def test_document_index_failure_has_context_and_is_logged(case: Case, caplog, stage: str) -> None:
    original = case.reader._store

    def fail():
        raise RuntimeError("synthetic-index-connection-failed")

    def broken_store(release):
        if stage == "connect":
            fail()
        source = original(release)
        source.load_existing_collection = fail
        return source

    case.reader._store = broken_store
    with pytest.raises(ImportErrorResponse, match="document_index_unavailable") as error:
        case.reader.content(ADMIN, LIBRARY, "v1", DOCUMENT)
    assert error.value.details == {
        "library": LIBRARY,
        "version": "v1",
        "document_id": DOCUMENT,
        "reason": "index_read_failed",
        "exception_type": "RuntimeError",
    }
    assert "synthetic-index-connection-failed" in caplog.text
    assert not case.fetches


def test_missing_version_and_document_are_explicit(case: Case) -> None:
    for version, document, code in [
        ("unknown", DOCUMENT, "library_version_not_found"),
        ("v2", "upload:missing.md", "document_not_found"),
    ]:
        with pytest.raises(ImportErrorResponse, match=code) as error:
            case.reader.content(ADMIN, LIBRARY, version, document)
        assert error.value.status == 404


def test_rollback_compares_by_identity_and_includes_both_one_sided_files(case: Case) -> None:
    # Equal names in different sources must remain separate files.
    case.entries["v1"]["source-a:同名.md"] = _entry("同名.md", "c", ["a-0"])
    case.entries["v2"]["source-b:同名.md"] = _entry("同名.md", "d", ["b-0"])
    unchanged = _entry("未变化.md", "e", ["same-0"])
    for entries in case.entries.values():
        entries["upload:same.md"] = unchanged
    result = case.reader.rollback_preview(ADMIN, LIBRARY, CURRENT)
    assert result["current"] == {"version": "v2", "previous_version": "v1", "generation": 2}
    files = {item["id"]: item for item in result["files"]}
    assert files[DOCUMENT]["action"] == "updated"
    assert (files[DOCUMENT]["before_chunks"], files[DOCUMENT]["after_chunks"]) == (2, 1)
    assert files["source-a:同名.md"]["action"] == "added"
    assert files["source-a:同名.md"]["before_chunks"] == 0
    assert files["source-b:同名.md"]["action"] == "removed"
    assert files["source-b:同名.md"]["after_chunks"] == 0
    assert files["upload:same.md"]["action"] == "unchanged"
    assert not case.fetches  # Preview only reads full passages after a file is selected.


@pytest.mark.parametrize(
    "expected",
    [ReleaseState("v2", "v1", 1), ReleaseState("v2", "v0", 2), ReleaseState("v1", "v2", 2)],
)
def test_stale_rollback_preview_is_rejected(case: Case, expected: ReleaseState) -> None:
    with pytest.raises(ImportErrorResponse, match="stale_library_release"):
        case.reader.rollback_preview(ADMIN, LIBRARY, expected)
    assert not case.fetches


def test_empty_library_versions_can_be_compared(case: Case) -> None:
    case.entries["v2"].clear()
    result = case.reader.rollback_preview(ADMIN, LIBRARY, CURRENT)
    assert result["files"][0]["action"] == "added"
    case.entries["v1"].clear()
    assert case.reader.rollback_preview(ADMIN, LIBRARY, CURRENT)["files"] == []


@pytest.mark.parametrize("operation", ["content", "preview"])
@pytest.mark.parametrize("restriction", ["denied", "isolated"])
def test_denial_prevents_reading(case: Case, operation: str, restriction: str) -> None:
    case.state[restriction] = True
    with pytest.raises(AccessDenied):
        if operation == "content":
            case.reader.content(ADMIN, LIBRARY, "v2", DOCUMENT)
        else:
            case.reader.rollback_preview(ADMIN, LIBRARY, CURRENT)
    assert not case.fetches


def test_access_revoked_while_reading_is_checked_again(case: Case) -> None:
    case.state["during_fetch"] = lambda: case.state.update(denied=True)
    with pytest.raises(AccessDenied):
        case.reader.content(ADMIN, LIBRARY, "v2", DOCUMENT)


def test_version_switched_during_preview_is_rejected(case: Case) -> None:
    del case.entries["v2"][DOCUMENT]["name"]
    case.state["during_fetch"] = lambda: case.state.update(current=ReleaseState("v3", "v2", 3))
    with pytest.raises(ImportErrorResponse, match="stale_library_release"):
        case.reader.rollback_preview(ADMIN, LIBRARY, CURRENT)


def test_http_boundary_checks_actor_allowlist_and_query(case: Case) -> None:
    app = FastAPI()

    @app.middleware("http")
    async def attach(request: Request, call_next: RequestResponseEndpoint) -> Response:
        actor = request.headers.get("x-synthetic-actor")
        if actor:
            request.state.principal = ADMIN if actor == "admin" else replace(ADMIN, is_admin=False)
        return await call_next(request)

    @app.exception_handler(AccessDenied)
    async def denied(_request: Request, error: AccessDenied) -> JSONResponse:
        return JSONResponse({"code": str(error)}, status_code=error.status)

    def authorize(actor: Principal) -> None:
        if not actor.is_admin:
            raise AccessDenied()

    imports = SimpleNamespace(
        authorize=authorize, registry=case.registry, connections=case.connections
    )
    install_library_imports(app, imports, {LIBRARY})
    client = TestClient(app)
    content = f"/api/admin/imports/{LIBRARY}/documents/content"
    query = {"version": "v1", "document_id": DOCUMENT}
    assert client.get(content, params=query).status_code == 401
    assert (
        client.get(content, params=query, headers={"x-synthetic-actor": "reader"}).status_code
        == 403
    )
    client.headers["x-synthetic-actor"] = "admin"
    response = client.get(content, params=query)
    assert response.status_code == 200
    assert response.json()["chunks"][0]["text"] == "旧版完整正文。"
    assert response.json()["original_url"] is None
    assert client.get(content.replace(LIBRARY, "other"), params=query).status_code == 404
    assert client.get(content, params={**query, "version": "../escape"}).status_code == 422
    for suffix in ["original", "review"]:
        assert client.get(content.removesuffix("content") + suffix, params=query).status_code == 404
    preview = f"/api/admin/imports/{LIBRARY}/rollback-preview"
    assert (
        client.get(
            preview, params={"version": "v2", "previous_version": "v1", "generation": 2}
        ).status_code
        == 200
    )
    assert (
        client.get(
            preview, params={"version": "v2", "previous_version": "v1", "generation": 1}
        ).status_code
        == 409
    )


@pytest.fixture
def directory_client(case: Case) -> TestClient:
    document = "directory-source:资料.pdf"
    for version, entries in case.entries.items():
        entries[document] = entries.pop(DOCUMENT)
        case.passages[version] = {
            key: replace(passage, source_key=document)
            for key, passage in case.passages[version].items()
        }

    def cited_file(library: str, version: str, source: str, chunk: str) -> dict[str, Any] | None:
        assert (library, source) == (LIBRARY, document)
        assert chunk == ("old-0" if version == "v1" else "new-0")
        if callback := case.state.get("during_original_lookup"):
            callback()
        if case.state.get("missing_original"):
            return None
        return {
            "path": "资料.pdf",
            "revision_id": "revision-" + version,
            "parsed_text": "原件解析修订 " + version,
        }

    def read_original(row: dict[str, Any]) -> bytes:
        if callback := case.state.get("during_original_read"):
            callback()
        return b"%PDF-synthetic-" + row["revision_id"].encode("ascii")

    app = FastAPI()

    @app.middleware("http")
    async def attach(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.principal = ADMIN
        return await call_next(request)

    @app.exception_handler(AccessDenied)
    async def denied(_request: Request, error: AccessDenied) -> JSONResponse:
        return JSONResponse({"code": str(error)}, status_code=error.status)

    @app.exception_handler(ImportErrorResponse)
    async def unavailable(_request: Request, error: ImportErrorResponse) -> JSONResponse:
        return JSONResponse({"code": str(error)}, status_code=error.status)

    def check(library: str) -> None:
        assert library == LIBRARY

    imports = SimpleNamespace(
        authorize=lambda _actor: None, registry=case.registry, connections=case.connections
    )
    directories = SimpleNamespace(cited_file=cited_file, read_original=read_original)
    install_library_documents(app, imports, directories, check)
    return TestClient(app)


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_directory_original_links_preserve_the_selected_revision(
    directory_client: TestClient, version: str
) -> None:
    base = f"/api/admin/imports/{LIBRARY}/documents"
    query = {"version": version, "document_id": "directory-source:资料.pdf"}
    content = directory_client.get(base + "/content", params=query)
    assert content.status_code == 200
    links = content.json()
    review = directory_client.get(links["review_url"])
    assert review.status_code == 200
    html = unescape(review.text)
    assert f"知识库版本 {version} · 文档修订 revision-{version}" in html
    assert "原件解析修订 " + version in html
    assert links["original_url"].removeprefix(base) + "&inline=1" in html
    original = directory_client.get(links["original_url"])
    assert original.status_code == 200
    assert original.content == b"%PDF-synthetic-revision-" + version.encode("ascii")
    assert original.headers["content-disposition"].startswith("attachment;")
    inline = directory_client.get(links["original_url"] + "&inline=1")
    assert inline.headers["content-type"] == "application/pdf"
    assert inline.headers["content-disposition"].startswith("inline;")
    assert inline.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("endpoint", ["content", "review", "original"])
@pytest.mark.parametrize("restriction", ["denied", "isolated"])
def test_access_lost_during_original_lookup_cannot_return_content(
    case: Case, directory_client: TestClient, endpoint: str, restriction: str
) -> None:
    case.state["during_original_lookup"] = lambda: case.state.update({restriction: True})
    response = directory_client.get(
        f"/api/admin/imports/{LIBRARY}/documents/{endpoint}",
        params={"version": "v1", "document_id": "directory-source:资料.pdf"},
    )
    assert response.status_code == 403
    assert "旧版完整正文" not in response.text
    assert "revision-v1" not in response.text


def test_access_lost_during_original_read_cannot_return_bytes(
    case: Case, directory_client: TestClient
) -> None:
    case.state["during_original_read"] = lambda: case.state.update(denied=True)
    response = directory_client.get(
        f"/api/admin/imports/{LIBRARY}/documents/original",
        params={"version": "v1", "document_id": "directory-source:资料.pdf"},
    )
    assert response.status_code == 403
    assert b"%PDF" not in response.content


def test_missing_directory_original_keeps_index_content_readable(
    case: Case, directory_client: TestClient
) -> None:
    case.state["missing_original"] = True
    base = f"/api/admin/imports/{LIBRARY}/documents"
    query = {"version": "v1", "document_id": "directory-source:资料.pdf"}
    content = directory_client.get(base + "/content", params=query)
    assert content.status_code == 200
    assert content.json()["chunks"][0]["text"] == "旧版完整正文。"
    assert content.json()["original_url"] is None
    assert content.json()["review_url"] is None
    for endpoint in ["review", "original"]:
        response = directory_client.get(base + "/" + endpoint, params=query)
        assert response.status_code == 404
        assert response.json()["code"] == "original_not_found"


@pytest.mark.parametrize("name", ["图.png", "报告.pdf"])
def test_original_view_keeps_version_query_when_requesting_inline_media(name: str) -> None:
    result = document_view(
        {"path": name}, "./original?version=v1&document_id=source%3Afile", release="v1"
    )
    html = bytes(result.body).decode("utf-8")
    assert "./original?version=v1&amp;document_id=source%3Afile&amp;inline=1" in html
    assert "?inline=1" not in html
