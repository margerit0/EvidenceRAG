"""Contract and isolated storage acceptance for the two Feishu intake entries."""

from __future__ import annotations

import json
from collections import Counter
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import pytest

from zhrag.deployment_backup import _original_inventory
from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.feishu_app import FeishuApp, FeishuError, FeishuScope, _failure
from zhrag.feishu_ingestion import FeishuIngestion
from zhrag.identity import AccessDenied, IdentityStore
from zhrag.index_publication import DENSE_WIDTH, EMBEDDING_MODEL
from zhrag.investigation_store import InvestigationStore
from zhrag.library_imports import ImportErrorResponse, LibraryImports
from zhrag.library_releases import ReleaseRegistry
from zhrag.milvus_connections import MilvusConnection, MilvusConnections
from zhrag.service.document_view import document_view

if TYPE_CHECKING:
    from pathlib import Path

    from zhrag.identity import Principal
    from zhrag.postgres import Postgres

APP = "cli_fixture"
WIKI = FeishuScope(APP, "wiki", "wikiroot", "fixture.feishu.cn")
DRIVE = FeishuScope(APP, "drive", "driveroot", "fixture.feishu.cn")
LIBRARY = "feishu-pilot"
A, B = "a" * 32, "b" * 32
MEDIA = b"# Attachment\nFeishu media marker M-43."
DRIVE_FILE = b"# Uploaded file\nFeishu Drive marker F-47."


def node(
    mount: str,
    token: str,
    title: str,
    parent: str,
    *,
    kind: str = "docx",
    children: bool = False,
    shortcut: bool = False,
) -> dict[str, Any]:
    return {
        "space_id": "1234",
        "node_token": mount,
        "obj_token": token,
        "obj_type": kind,
        "title": title,
        "parent_node_token": parent,
        "has_child": children,
        "obj_edit_time": "111",
        "node_type": "shortcut" if shortcut else "origin",
    }


def text_block(id: str, kind: str, text: str, *children: str) -> dict[str, Any]:
    return {
        "block_id": id,
        "children": children,
        kind: {"elements": [{"text_run": {"content": text}}]},
    }


class FakeFeishu:
    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()
        self.break_once: dict[str, FeishuError] = {}
        self.revoke_path = ""
        self.expire_token = False
        self.mode = "first"
        self.revision = 1
        self.edit_on_page = False
        self.drive_shortcut = False

    def app(self) -> FeishuApp:
        return FeishuApp(APP, "synthetic-secret", transport=self.request)

    def request(self, url: str, token: str, body: dict[str, str] | None, limit: int) -> bytes:
        parsed = urlsplit(url)
        path, params = parsed.path, parse_qs(parsed.query)
        cursor = params.get("page_token", [""])[0]
        key = f"{path}:{cursor}" if cursor else path
        self.calls[key] += 1
        if key in self.break_once:
            raise self.break_once.pop(key)
        if path == "/auth/v3/tenant_access_token/internal":
            assert body == {"app_id": APP, "app_secret": "synthetic-secret"} and not token
            payload = {"code": 0, "tenant_access_token": "t-offline", "expire": 3600}
            return json.dumps(payload).encode()
        assert token == "t-offline" and body is None and limit > 0
        if self.expire_token:
            self.expire_token = False
            return b'{"code":99991663,"msg":"expired"}'
        if self.revoke_path and path == self.revoke_path:
            return b'{"code":99991672,"msg":"denied"}'
        data = self.data(path, params)
        if isinstance(data, bytes):
            return data
        if self.edit_on_page and path == "/docx/v1/documents/policy/blocks" and cursor:
            self.edit_on_page = False
            self.revision += 1
        return json.dumps({"code": 0, "data": data}, ensure_ascii=False).encode()

    def data(self, path: str, params: dict[str, list[str]]) -> Any:  # noqa: PLR0911, PLR0912
        if path == "/wiki/v2/spaces/get_node":
            assert params == {"token": ["wikiroot"]}
            return {"node": node("wikiroot", "docroot", "知识入口", "", children=True)}
        if path == "/wiki/v2/spaces/1234/nodes":
            parent = params["parent_node_token"][0]
            cursor = params.get("page_token", [""])[0]
            if parent == "wikiroot" and not cursor:
                items = [node("branches", "docfolder", "附录", parent, children=True)]
                if self.mode == "first":
                    items += [
                        node("mounta", "policy", "原制度", parent),
                        node("remove", "oldpolicy", "旧资料", parent),
                    ]
                return {"items": items, "has_more": True, "page_token": "wiki-next"}
            if parent == "wikiroot":
                assert cursor == "wiki-next"
                return {
                    "items": [
                        node("sheetmount", "sheet01", "金额表", parent, kind="sheet"),
                        node("base", "base001", "多维表格", parent, kind="bitable"),
                    ],
                    "has_more": False,
                }
            assert parent == "branches" and not cursor
            items = []
            if self.mode in {"first", "moved"}:
                items.append(node("mountb", "policy", "制度快捷方式", parent, shortcut=True))
            if self.mode == "moved":
                items.append(node("mounta", "policy", "新制度名", parent))
            if self.mode == "alias":
                items.append(node("mountb", "policy", "制度快捷方式", parent, shortcut=True))
            return {"items": items, "has_more": False}
        if path == "/drive/v1/files":
            folder = params["folder_token"][0]
            if folder == "driveroot":
                return {
                    "files": [{"token": "nested", "name": "子目录", "type": "folder"}],
                    "has_more": False,
                }
            assert folder == "nested"
            if self.drive_shortcut:
                return {
                    "files": [
                        {
                            "token": "filealias",
                            "name": "上传资料",
                            "type": "shortcut",
                            "shortcut_info": {"target_type": "file", "target_token": "upload"},
                        }
                    ],
                    "has_more": False,
                }
            return {
                "files": [
                    {"token": "upload", "name": "上传.txt", "type": "file", "modified_time": "6"}
                ],
                "has_more": False,
            }
        if path == "/drive/v1/files/upload/download":
            return DRIVE_FILE
        if path == "/drive/v1/medias/media01/download":
            assert json.loads(params["extra"][0]) == {"drive_route_token": "policy"}
            return MEDIA
        if path == "/sheets/v3/spreadsheets/sheet01/sheets/query":
            return {
                "sheets": [
                    {
                        "sheet_id": "tab01",
                        "title": "采购",
                        "grid_properties": {"row_count": 2, "column_count": 2},
                    },
                ]
            }
        if path == "/sheets/v2/spreadsheets/sheet01/values/tab01!A1:B2":
            assert params == {
                "valueRenderOption": ["FormattedValue"],
                "dateTimeRenderOption": ["FormattedString"],
            }
            return {
                "revision": 3,
                "valueRange": {"values": [["项目", "金额"], ["零件", "¥120.50"]]},
            }
        stem = "/docx/v1/documents/"
        assert path.startswith(stem)
        token, _, endpoint = path.removeprefix(stem).partition("/")
        assert token in {"docroot", "docfolder", "oldpolicy", "policy"}
        if not endpoint:
            return {"document": {"document_id": token, "revision_id": self.revision}}
        assert endpoint == "blocks" and params["document_revision_id"] == ["-1"]
        if token != "policy":
            return {"items": [text_block(token, "page", f"合成文档 {token}")], "has_more": False}
        if "page_token" not in params:
            return {
                "items": [
                    text_block(token, "page", "操作手册", "heading", "paragraph", "table", "asset"),
                    text_block("heading", "heading1", "审计流程"),
                ],
                "has_more": True,
                "page_token": "doc-next",
            }
        assert params["page_token"] == ["doc-next"]
        return {
            "items": [
                text_block("paragraph", "text", f"飞书流程标记 W-{40 + self.revision}"),
                {
                    "block_id": "table",
                    "table": {"property": {"row_size": 1, "column_size": 2}, "cells": ["a1", "b1"]},
                },
                {"block_id": "a1", "table_cell": {}, "children": ["text1"]},
                {"block_id": "b1", "table_cell": {}, "children": ["text2"]},
                text_block("text1", "text", "门槛"),
                text_block("text2", "text", "¥77.50"),
                {"block_id": "asset", "file": {"token": "media01", "name": "附件.md"}},
            ],
            "has_more": False,
        }


def _actor(db: Postgres) -> tuple[IdentityStore, Principal]:
    identity = IdentityStore(db)
    identity.create_library(LIBRARY, "Feishu private trial")
    identity.create_account("feishu-admin", "synthetic-feishu-password", admin=True)
    actor = identity.authenticate(
        identity.sign_in("feishu-admin", "synthetic-feishu-password", "feishu-test")
    )
    assert actor
    with db.transaction() as connection:
        connection.execute("INSERT INTO library_members VALUES (%s,%s)", (actor.id, LIBRARY))
    return identity, actor


def _current(directory: DirectoryIngestion, actor: Principal, source: str = A) -> dict[str, Any]:
    return next(
        item for item in directory.catalog(actor, LIBRARY)["feishu"] if item["source_id"] == source
    )


def _sync(worker: FeishuIngestion, actor: Principal, source: str = A) -> None:
    worker.command(actor, LIBRARY, source, "sync")
    assert worker.process_next()


def _parsed(directory: DirectoryIngestion, actor: Principal, source: str = A) -> dict[str, Any]:
    while directory.process_next():
        pass
    return directory.status(actor, LIBRARY, _current(directory, actor, source)["batch"])


def test_feishu_token_refresh_and_error_classification() -> None:
    remote = FakeFeishu()
    remote.expire_token = True
    assert remote.app().get(DRIVE, "/drive/v1/files", folder_token="driveroot")["files"]
    assert remote.calls["/auth/v3/tenant_access_token/internal"] == 2
    assert DRIVE.link("sheet", "sheet01") == "https://fixture.feishu.cn/sheets/sheet01"
    assert _failure(429, 0, "", "123").retry == 123
    assert _failure(200, 99991673, "").isolate
    assert _failure(404, 0, "").isolate
    assert not _failure(503, 0, "").isolate
    with pytest.raises(ValueError, match="invalid_feishu_scope"):
        FeishuScope(APP, "wiki", "wikiroot", "fixture.feishu.cn.evil.invalid")


def _assert_checkpoint_originals(pg_database: Postgres, directory: DirectoryIngestion) -> None:
    with pg_database.transaction() as db:
        # The backup must include captured bytes before Feishu creates directory_files rows.
        assert db.execute("SELECT 1 FROM directory_files").fetchone() is None
        entries = _original_inventory(db)
        assert entries
        for entry in entries:
            entry.verify(directory.originals)


def test_feishu_page_and_download_resume(pg_database: Postgres, tmp_path: Path) -> None:  # noqa: PLR0915 - one checkpoint lifecycle
    _, actor = _actor(pg_database)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    remote = FakeFeishu()
    worker = FeishuIngestion(directory, remote.app())
    worker.create(actor, LIBRARY, A, "合成 Wiki", WIKI, interval=60)
    nodes = "/wiki/v2/spaces/1234/nodes"
    remote.break_once[nodes + ":wiki-next"] = FeishuError("feishu_network")
    assert worker.process_next()
    assert _current(directory, actor)["batch"] is None
    assert _current(directory, actor)["error_step"] == "list"
    assert not directory.process_next() and not worker.process_next()
    with pg_database.transaction() as db:
        db.execute("UPDATE feishu_sources SET lease_until=clock_timestamp()-interval '1 second'")
    download = "/drive/v1/medias/media01/download"
    good_document = "/docx/v1/documents/oldpolicy"
    remote.break_once[download] = FeishuError("feishu_network")
    worker = FeishuIngestion(directory, remote.app())
    _sync(worker, actor)
    assert remote.calls[nodes] == 2  # root first page plus one child listing
    assert remote.calls[nodes + ":wiki-next"] == 2
    assert remote.calls[good_document] == 2
    assert _current(directory, actor)["batch"] is None
    assert _current(directory, actor)["error_step"] == "download"
    assert _current(directory, actor)["pending_errors"][0]["path"].endswith("附件.md")
    _assert_checkpoint_originals(pg_database, directory)
    _sync(worker, actor)
    assert remote.calls[download] == 2 and remote.calls[good_document] == 2
    result = _parsed(directory, actor)
    assert result["removals"] == []
    assert result["remote_skipped"] == [
        {"path": "知识入口/多维表格", "reason": "feishu_unsupported:bitable"}
    ]
    assert all(item["status"] == "ready" for item in result["files"])
    policy = next(item for item in result["files"] if item["document_id"].endswith("/docx/policy"))
    assert len(policy["mounts"]) == 2
    review = directory.review(actor, LIBRARY, result["id"], policy["ordinal"])
    assert review["parsed_result"]["parser"] == "feishu-docx-blocks-v1"
    html = document_view(review, "./original").body.decode()
    assert "飞书表格 table" in html and "¥77.50" in html
    assert "https://fixture.feishu.cn/wiki/mounta" in html
    assert (
        json.loads(directory.original(actor, LIBRARY, result["id"], policy["ordinal"])[1])[
            "revision"
        ]
        == 1
    )
    table = next(item for item in result["files"] if item["document_id"].endswith("/sheet/sheet01"))
    review = directory.review(actor, LIBRARY, result["id"], table["ordinal"])
    assert "tab01!A2:B2" in document_view(review, "./original").body.decode()
    assert "¥120.50" in review["parsed_text"]

    # Replaying a failed download loads captures through PostgreSQL JSONB.
    # Unchanged source data must still resolve to the existing review batch.
    remote.break_once[download] = FeishuError("feishu_network")
    _sync(worker, actor)
    assert _current(directory, actor)["error_step"] == "download"
    assert _current(directory, actor)["batch"] == result["id"]
    worker = FeishuIngestion(directory, remote.app())
    _sync(worker, actor)
    assert _current(directory, actor)["error"] is None
    assert _parsed(directory, actor)["id"] == result["id"]

    remote.edit_on_page = True
    _sync(worker, actor)
    assert _current(directory, actor)["batch"] == result["id"]
    assert _current(directory, actor)["error"] == "feishu_inventory_changed"
    _sync(worker, actor)
    assert _parsed(directory, actor)["id"] != result["id"]


class Embedder:
    config = SimpleNamespace(model=EMBEDDING_MODEL)

    def embed_all(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, *([0.0] * (DENSE_WIDTH - 1))] for _ in texts]


def test_feishu_publish_mounts_and_reauthorize(  # noqa: PLR0915
    pg_database: Postgres,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("milvus_lite")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    identity, actor = _actor(pg_database)
    registry = ReleaseRegistry(pg_database)
    directories = DirectoryIngestion(registry, tmp_path / "feishu-originals")
    remote = FakeFeishu()
    worker = FeishuIngestion(directories, remote.app())
    worker.create(actor, LIBRARY, A, "合成 Wiki", WIKI, interval=60)
    worker.create(actor, LIBRARY, B, "合成云盘", DRIVE, interval=60)
    assert worker.process_next() and worker.process_next() and not worker.process_next()
    uri = str(tmp_path / "feishu-milvus.db")
    imports = LibraryImports(
        registry, MilvusConnections({}), uri, MilvusConnection(uri), Embedder()
    )  # type: ignore[arg-type]

    def prepare(status: dict[str, Any]) -> str:
        generation = status["base_generation"]
        change = directories.preparation(
            actor,
            LIBRARY,
            status["id"],
            generation,
            skip_failed=False,
            remove=[item["id"] for item in status["removals"]],
        )
        imports.prepare_directory(
            actor,
            LIBRARY,
            change.version,
            generation,
            plans=change.plans,
            removing=change.removing,
            skipped=change.skipped,
            feishu_batch=change.feishu_batch,
        )
        return change.version

    initial = _parsed(directories, actor)
    first = prepare(initial)
    imports.publish(actor, LIBRARY, first)
    drive = _parsed(directories, actor, B)
    drive_version = prepare(drive)
    drive_active = imports.publish(actor, LIBRARY, drive_version)
    assert directories.original(actor, LIBRARY, drive["id"], 0)[1] == DRIVE_FILE
    assert _current(directories, actor, B)["published_revision"] == drive["remote_commit"]
    assert _current(directories, actor)["published_revision"] == initial["remote_commit"]
    target = f"directory-{A}:{APP}/docx/policy"
    manifest = registry.get(LIBRARY, drive_version).artifacts()[0].documents
    chunk = manifest[target]["chunk_ids"][0]
    old = directories.cited_file(LIBRARY, drive_version, target, chunk)
    assert old and old["path"] == "知识入口/原制度.docx.json"

    remote.drive_shortcut = True
    _sync(worker, actor, B)
    drive_alias = _parsed(directories, actor, B)
    assert drive_alias["files"] == [] and drive_alias["removals"] == []
    assert drive_alias["remote_skipped"] == [
        {"path": "子目录/上传资料", "reason": "feishu_unsupported:file"}
    ]

    remote.mode = "moved"
    remote.break_once["/wiki/v2/spaces/1234/nodes:wiki-next"] = FeishuError("feishu_network")
    with pg_database.transaction() as db:
        db.execute(
            "UPDATE feishu_sources SET next_check=clock_timestamp() WHERE source_id=%s", (A,)
        )
    assert worker.process_next()  # scheduled reconciliation
    assert _parsed(directories, actor)["id"] == initial["id"]
    assert _parsed(directories, actor)["removals"] == []
    remote.break_once["/drive/v1/medias/media01/download"] = FeishuError("feishu_network")
    _sync(worker, actor)
    assert _parsed(directories, actor)["removals"] == []
    _sync(worker, actor)
    moved = _parsed(directories, actor)
    assert [item["name"] for item in moved["removals"]] == ["合成 Wiki/知识入口/旧资料.docx.json"]
    policy = next(item for item in moved["files"] if item["document_id"] == target)
    assert policy["changes"] == "updated" and policy["path"] == "知识入口/附录/新制度名.docx.json"
    assert len(policy["mounts"]) == 2
    move_version = prepare(moved)
    moved_active = imports.publish(actor, LIBRARY, move_version)
    assert moved_active.previous_version == drive_active.version
    assert (
        directories.read_original(old)
        == directories.original(actor, LIBRARY, moved["id"], policy["ordinal"])[1]
    )

    remote.mode = "alias"
    _sync(worker, actor)
    alias = _parsed(directories, actor)
    assert alias["removals"] == []
    assert (
        next(item for item in alias["files"] if item["document_id"] == target)["changes"]
        == "updated"
    )
    draft = prepare(alias)
    remote.mode = "empty"
    _sync(worker, actor)
    missing = _parsed(directories, actor)
    assert target in {item["id"] for item in missing["removals"]}
    assert registry.active(LIBRARY).version == move_version

    store = InvestigationStore(pg_database)
    run = store.create(
        "m4-run",
        "synthetic question",
        "offline",
        created_by=actor.id,
        library_id=LIBRARY,
        profile="offline",
        snapshot="offline",
        settings={},
        checkpoint={"phase": "queued"},
    )
    remote.revoke_path = "/sheets/v3/spreadsheets/sheet01/sheets/query"
    _sync(worker, actor)
    status = _current(directories, actor)
    assert status["isolated"] and status["error"] == "feishu_scope_denied"
    assert status["error_step"] == "read"
    assert status["batch"] is None and not status["access_rechecked"]
    assert imports.status(actor, LIBRARY)["documents"] == []
    assert LIBRARY not in {item["id"] for item in identity.visible_libraries(actor)}
    assert store.list_runs(actor) == []
    with pytest.raises(AccessDenied):
        store.event_page(actor, run, 0)
    with pytest.raises(AccessDenied):
        directories.cited_file(LIBRARY, drive_version, target, chunk)
    with pytest.raises(AccessDenied):
        imports.rollback(actor, LIBRARY, moved_active, "blocked-rollback")
    with pytest.raises(ImportErrorResponse, match="feishu_access_unverified"):
        worker.command(actor, LIBRARY, A, "restore")

    remote.revoke_path = ""
    remote.revision = 2
    _sync(worker, actor)
    assert _current(directories, actor)["access_rechecked"]
    with pytest.raises(AccessDenied):
        identity.authorize(actor, LIBRARY)
    worker.command(actor, LIBRARY, A, "restore")
    fresh = _parsed(directories, actor)
    assert fresh["id"] != missing["id"] and target in {item["id"] for item in fresh["removals"]}
    with pytest.raises(ImportErrorResponse, match="stale_library_release"):
        imports.publish(actor, LIBRARY, draft)
    fresh_active = imports.publish(actor, LIBRARY, prepare(fresh))
    assert target not in registry.get(LIBRARY, fresh_active.version).artifacts()[0].documents
    assert imports.rollback(actor, LIBRARY, fresh_active, "feishu-rollback").version == move_version
    assert directories.cited_file(LIBRARY, drive_version, target, chunk) is not None
