"""Web-created libraries remain usable, private and scoped after restart."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from fastapi.testclient import TestClient

from test_agent import ANSWER, READ, SEARCH, make_agent
from test_serve import serve
from test_service import FakeRetriever
from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.identity import AccessDenied, IdentityStore
from zhrag.index_publication import EMBEDDING_MODEL
from zhrag.investigation_executor import InvestigationExecutor, InvestigationProfile
from zhrag.investigation_store import InvestigationStore
from zhrag.library_catalog import LibraryCatalog
from zhrag.library_imports import ImportedFile, ImportErrorResponse, LibraryImports
from zhrag.library_releases import Release, ReleaseRegistry, ReleaseState
from zhrag.milvus_connections import MilvusConnection, MilvusConnections
from zhrag.retrieval.online import OnlineRetriever
from zhrag.service.access import LibraryRuntime, SharedService
from zhrag.service.app import _AdmissionGate, create_app

if TYPE_CHECKING:
    from pathlib import Path

    from zhrag.identity import Principal
    from zhrag.postgres import Postgres

ORIGIN = "http://127.0.0.1"
PASSWORD = "synthetic-library-password"
REQUEST = "a" * 32


def _identity(database: Postgres) -> tuple[IdentityStore, Principal]:
    identity = IdentityStore(database)
    identity.create_library("seed", "Synthetic mounted library", all_users=True)
    for username, admin in (("creator", True), ("other-admin", True), ("reader", False)):
        identity.create_account(username, PASSWORD, admin=admin)
    token = identity.sign_in("creator", PASSWORD, "synthetic-login")
    actor = identity.authenticate(token)
    assert actor is not None
    return identity, actor


def _catalog(database: Postgres, *, scope: str = "synthetic-deployment") -> LibraryCatalog:
    registry = ReleaseRegistry(database)
    retriever = cast(OnlineRetriever, FakeRetriever())

    def load(library: str) -> LibraryRuntime:
        return LibraryRuntime(retriever, "synthetic-snapshot", {}, registry.active(library).version)

    return LibraryCatalog(database, ["seed"], scope, load)


def _imports(database: Postgres) -> LibraryImports:
    return LibraryImports(
        ReleaseRegistry(database),
        MilvusConnections({}),
        "synthetic-storage.db",
        MilvusConnection("synthetic-storage.db"),
        SimpleNamespace(config=SimpleNamespace(model=EMBEDDING_MODEL)),
    )


def test_atomic_creation_retry_restart_and_deployment_scope(pg_database: Postgres) -> None:
    identity, actor = _identity(pg_database)
    catalog = _catalog(pg_database)
    with ThreadPoolExecutor(max_workers=2) as pool:
        created = list(pool.map(lambda _: catalog.create(actor, "RagData", REQUEST), range(2)))
    assert created[0] == created[1]
    library = created[0]["id"]
    assert library in catalog and catalog[library].version is None
    restarted = _catalog(pg_database)
    assert library in restarted and library in list(restarted)
    assert library not in _catalog(pg_database, scope="other-deployment")
    identity.create_library("unmounted", "Synthetic unmounted CLI library")
    assert "unmounted" not in restarted
    assert {row["id"] for row in identity.visible_libraries(actor)} >= {library}
    with pg_database.transaction() as db:
        assert db.execute("SELECT all_users FROM libraries WHERE id=%s", (library,)).fetchone() == {
            "all_users": False
        }
        assert db.execute(
            "SELECT user_id FROM library_members WHERE library_id=%s", (library,)
        ).fetchall() == [{"user_id": actor.id}]
        assert db.execute(
            "SELECT count(*) AS n FROM audit_events "
            "WHERE action='library.create' AND library_id=%s",
            (library,),
        ).fetchone() == {"n": 1}
    with pytest.raises(ImportErrorResponse, match="library_creation_conflict"):
        catalog.create(actor, "Changed", REQUEST)
    assert catalog.create(actor, "RagData", REQUEST) == created[0]


@pytest.mark.parametrize("name", [" ", "x" * 101, "Synthetic\x00name"])
def test_invalid_names_create_no_records(pg_database: Postgres, name: str) -> None:
    _, actor = _identity(pg_database)
    catalog = _catalog(pg_database)
    with pytest.raises(ImportErrorResponse, match="invalid_library"):
        catalog.create(actor, name, REQUEST)
    assert list(catalog) == ["seed"]


@pytest.mark.parametrize("change", ["logout", "disable", "demote"])
def test_live_admin_session_required(pg_database: Postgres, change: str) -> None:
    identity, actor = _identity(pg_database)
    catalog = _catalog(pg_database)
    if change == "logout":
        identity.sign_out(actor, "synthetic-logout")
    else:
        column = "enabled" if change == "disable" else "is_admin"
        with pg_database.transaction() as db:
            db.execute(f"UPDATE users SET {column}=false WHERE id=%s", (actor.id,))
    with pytest.raises(AccessDenied):
        catalog.create(actor, "RagData", REQUEST)
    assert list(catalog) == ["seed"]


def test_web_library_access_editor_preserves_source_requirements(pg_database: Postgres) -> None:
    identity, creator = _identity(pg_database)
    catalog = _catalog(pg_database)
    library = catalog.create(creator, "Test library", REQUEST)["id"]
    imports = _imports(pg_database)
    shared = SharedService(identity, catalog, ORIGIN, catalog.load, library_imports=imports)
    app = create_app(catalog["seed"].retriever, shared=shared)
    url = f"/api/admin/libraries/{library}/access"
    private = {"all_users": False, "member_ids": [creator.id]}
    opened = {**private, "all_users": True}
    with TestClient(app, base_url=ORIGIN) as admin:
        login = {"username": "other-admin", "password": PASSWORD}
        assert admin.post("/api/session/login", json=login).status_code == 200

        def available() -> bool:
            choices = admin.get("/api/admin/imports").json()["libraries"]
            return any(item["id"] == library for item in choices)

        assert not available()
        assert admin.put(url, json={**opened, "expected": private}).status_code == 204
        assert available()
        assert admin.put(url, json={**private, "expected": opened}).status_code == 204
        assert not available()
        with pg_database.transaction() as db:
            db.execute(
                "INSERT INTO feishu_apps (library_id,app_id,encrypted_app_secret) "
                "VALUES (%s,'app','synthetic')",
                (library,),
            )
        denied = admin.put(url, json={**opened, "expected": private})
        assert denied.status_code == 409 and denied.json()["code"] == "restricted_library_required"
        assert not available()


def test_create_api_sources_membership_and_published_search(
    pg_database: Postgres, tmp_path: Path
) -> None:
    identity, actor = _identity(pg_database)
    imports = _imports(pg_database)
    directory = DirectoryIngestion(imports.registry, tmp_path / "originals")

    def application():
        restarted = _catalog(pg_database)
        shared = SharedService(
            identity,
            restarted,
            ORIGIN,
            restarted.load,
            library_imports=imports,
            directory_ingestion=directory,
        )
        return create_app(restarted["seed"].retriever, shared=shared)

    with TestClient(application(), base_url=ORIGIN) as client:
        body = {"name": "RagData", "request_id": REQUEST}
        assert client.post("/api/admin/imports", json=body).status_code == 401
        login = {"username": "creator", "password": PASSWORD}
        assert client.post("/api/session/login", json=login).status_code == 200
        assert client.get("/api/admin/imports").json()["create_library"] is True
        assert (
            client.post("/api/admin/imports", json={**body, "all_users": True}).status_code == 422
        )
        response = client.post("/api/admin/imports", json=body)
        assert response.status_code == 201, response.text
        library = response.json()["id"]
        assert library in {row["id"] for row in client.get("/api/session").json()["libraries"]}
        status = client.get(f"/api/admin/imports/{library}")
        assert status.status_code == 200 and status.json()["current"]["version"] is None
        github = f"/api/admin/directory-ingestion/{library}"
        assert client.get(github + "/github-apps").json() == {"apps": []}
        source = {
            "name": "Synthetic GitHub source",
            "installation": 17,
            "repository_id": 44,
            "owner": "synthetic-owner",
            "repository": "synthetic-docs",
            "branch": "main",
            "directory": "",
            "readers_confirmed": True,
        }
        assert client.post(github + "/github/" + "b" * 32, json=source).status_code == 204
        assert len(client.get(github).json()["github"]) == 1
        access = client.get("/api/admin/access").json()
        assert next(row for row in access["libraries"] if row["id"] == library)["restricted_only"]
        policy = {"member_ids": [actor.id], "all_users": False}
        denied = client.put(
            f"/api/admin/libraries/{library}/access",
            json={**policy, "all_users": True, "expected": policy},
        )
        assert denied.status_code == 409 and denied.json()["code"] == "restricted_library_required"
        search = {"query": "Synthetic document", "library_id": library}
        assert client.post("/api/search", json=search).status_code == 409
        imports.registry.switch(
            actor,
            library,
            "register",
            "synthetic-publish",
            ReleaseState(None, None, 0),
            version="synthetic-v1",
            initial=Release("synthetic-storage.db", "synthetic", "synthetic-snapshot", "{}", "{}"),
        )
        assert client.post("/api/search", json=search).status_code == 200
        assert (
            client.post("/api/session/login", json={**login, "username": "other-admin"}).status_code
            == 200
        )
        assert library not in {row["id"] for row in client.get("/api/session").json()["libraries"]}
        assert client.get(f"/api/admin/imports/{library}").status_code == 403
        assert client.get(github + "/github-apps").status_code == 403
        other_token = identity.sign_in("other-admin", PASSWORD, "synthetic-other-login")
        other = identity.authenticate(other_token)
        assert other is not None
        with pytest.raises(AccessDenied):
            imports.prepare(
                other, library, "import-" + "c" * 32, 1, [ImportedFile("test.md", "Synthetic")]
            )
        assert (
            client.post("/api/session/login", json={**login, "username": "reader"}).status_code
            == 200
        )
        assert (
            client.post("/api/admin/imports", json={**body, "request_id": "d" * 32}).status_code
            == 403
        )
    with TestClient(application(), base_url=ORIGIN) as restarted:
        assert restarted.post("/api/session/login", json=login).status_code == 200
        assert library in {row["id"] for row in restarted.get("/api/session").json()["libraries"]}
        assert len(restarted.get(github).json()["github"]) == 1
        assert restarted.post("/api/search", json=search).status_code == 200


def test_dispatcher_runs_a_library_created_after_startup(pg_database: Postgres) -> None:
    _, actor = _identity(pg_database)
    catalog = _catalog(pg_database)
    agent, _ = make_agent(SEARCH, READ, ANSWER)
    profile = InvestigationProfile("synthetic-snapshot-v1", {"fake": agent})
    store = InvestigationStore(pg_database)
    executor = InvestigationExecutor(
        store,
        {"seed": profile},
        _AdmissionGate(1),
        historical_profile=lambda *_args: profile,
        library_ids=catalog,
    )
    library = catalog.create(actor, "RagData", REQUEST)["id"]
    run_id = executor.create(
        "synthetic-create-run",
        "合成问题",
        "fake",
        library_id=library,
        created_by=actor.id,
        actor=actor,
        selected=profile,
    )
    try:
        executor.tick()
        deadline = time.monotonic() + 10
        while store.get(run_id)["status"] in {"queued", "running"} and time.monotonic() < deadline:
            time.sleep(0.025)
        assert store.get(run_id)["status"] == "completed"
    finally:
        executor.close()


def test_historical_runtime_cannot_load_another_deployments_library(pg_database: Postgres) -> None:
    _, actor = _identity(pg_database)
    foreign = _catalog(pg_database, scope="other-deployment").create(actor, "Other", REQUEST)
    with ExitStack() as stack:
        runtimes = serve._ManagedRuntimes(
            ReleaseRegistry(pg_database),
            SimpleNamespace(managed_libraries=["seed"]),
            stack,
            MilvusConnections({}),
            _imports(pg_database),
        )
        runtimes.catalog = _catalog(pg_database)
        with pytest.raises(ValueError, match="not mounted"):
            runtimes.historical(foreign["id"], "synthetic-version", "synthetic-snapshot")
