"""Directory upload, authorization, and durable parse lease regressions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from zhrag.directory_ingestion import DirectoryIngestion, UploadFile
from zhrag.identity import IdentityStore
from zhrag.library_imports import ImportErrorResponse
from zhrag.library_releases import ReleaseRegistry
from zhrag.service.library_imports import install_library_imports

if TYPE_CHECKING:
    from pathlib import Path

    from zhrag.identity import Principal
    from zhrag.postgres import Postgres

LIBRARY = "synthetic"
SOURCE = "a" * 32
BATCH = "b" * 32
URL = f"/api/admin/directory-ingestion/{LIBRARY}"


@pytest.mark.parametrize(
    "path", ["/a.txt", "C:/a.txt", "../a.txt", "中/../a.txt", "a//b.txt", "x\\a.txt", "x/a.exe"]
)
def test_invalid_directory_paths(path: str) -> None:
    with pytest.raises(ImportErrorResponse):
        UploadFile.normalize(path, 10)


class AdminOnly:
    def __init__(self, directory: DirectoryIngestion):
        self.directory = directory

    def authorize(self, actor: Principal) -> None:
        self.directory.catalog(actor, LIBRARY)


def test_directory_stream_retry_and_lease(pg_database: Postgres, tmp_path: Path) -> None:
    identity = IdentityStore(pg_database)
    identity.create_library(LIBRARY, "测试库", all_users=False)
    identity.create_account("directory-admin", "synthetic-test-password", admin=True)
    token = identity.sign_in("directory-admin", "synthetic-test-password", "test-directory")
    assert token is not None
    actor = identity.authenticate(token)
    assert actor is not None
    originals = tmp_path / "originals"
    registry = ReleaseRegistry(pg_database)
    service = DirectoryIngestion(registry, originals)
    app = FastAPI()

    @app.middleware("http")
    async def attach_actor(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.principal = actor
        return await call_next(request)

    install_library_imports(app, AdminOnly(service), {LIBRARY}, service)  # type: ignore[arg-type]
    client = TestClient(app)
    assert client.post(f"{URL}/sources/{SOURCE}", json={"name": "一号库"}).status_code == 204
    data = {"source_id": SOURCE, "files": [{"path": "部门/原件.md", "size": 9}]}
    route = f"{URL}/batches/{BATCH}"
    assert client.post(route, json=data).status_code == 204
    assert client.post(route, json=data).status_code == 204
    duplicate = {
        "source_id": SOURCE,
        "files": [data["files"][0], {"path": "部门/原件.MD", "size": 9}],
    }
    assert client.post(f"{URL}/batches/{'c' * 32}", json=duplicate).json()["code"] == (
        "duplicate_directory_path"
    )
    path = route + "/files/0"
    headers = {"Content-Type": "application/octet-stream"}
    assert client.put(path, content=b"short", headers=headers).status_code == 422
    assert not list(originals.iterdir())
    raw = b"# A\nBody."
    assert client.put(path, content=raw, headers=headers).status_code == 204
    assert client.put(path, content=raw, headers=headers).status_code == 204
    assert client.put(path, content=b"# B\nNext.", headers=headers).status_code == 409
    assert len(list(originals.iterdir())) == 1
    assert client.get(path + "/original").content == raw
    assert client.get(path + "/preview").status_code == 409

    with pg_database.transaction() as db:
        db.execute(
            """UPDATE directory_files SET status='processing',attempt=1,
            lease_until=clock_timestamp()-interval '1 second'"""
        )
    restarted = DirectoryIngestion(registry, originals)
    assert restarted.process_next()
    assert not restarted.process_next()
    assert client.get(path + "/preview").text == "# A\nBody."
    assert client.get(route).json()["files"][0] == {
        "ordinal": 0,
        "path": "部门/原件.md",
        "size": 9,
        "status": "ready",
        "attempts": 2,
        "error": None,
        "has_original": True,
        "chunks": 1,
        "changes": "added",
        "document_id": f"directory-{SOURCE}:部门/原件.md",
    }

    _assert_failed_retry(client, restarted, headers)


def _assert_failed_retry(
    client: TestClient, restarted: DirectoryIngestion, headers: dict[str, str]
) -> None:
    damaged_batch = f"{URL}/batches/{'d' * 32}"
    damaged = {"source_id": SOURCE, "files": [{"path": "无效.txt", "size": 1}]}
    assert client.post(damaged_batch, json=damaged).status_code == 204
    assert (
        client.put(damaged_batch + "/files/0", content=b"\xff", headers=headers).status_code == 204
    )
    assert restarted.process_next()
    file = client.get(damaged_batch).json()["files"][0]
    assert (file["status"], file["error"], file["attempts"]) == ("failed", "invalid_text", 1)
    assert client.post(damaged_batch + "/prepare", json={"base_generation": 0}).json()["code"] == (
        "directory_batch_failed"
    )
    assert client.post(damaged_batch + "/retry").status_code == 204
    assert restarted.process_next()
    file = client.get(damaged_batch).json()["files"][0]
    assert (file["status"], file["error"], file["attempts"]) == ("failed", "invalid_text", 2)
