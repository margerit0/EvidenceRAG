"""Synthetic credentials exercise configuration, isolation and worker rotation."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from test_feishu_ingestion import WIKI, FakeFeishu
from zhrag import feishu_credentials
from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.feishu_app import FeishuError
from zhrag.feishu_credentials import FeishuCredentials
from zhrag.feishu_ingestion import FeishuIngestion
from zhrag.identity import AccessDenied, IdentityStore
from zhrag.library_imports import ImportErrorResponse
from zhrag.library_releases import ReleaseRegistry
from zhrag.service.library_imports import install_library_imports

if TYPE_CHECKING:
    from pathlib import Path

    from zhrag.identity import Principal
    from zhrag.postgres import Postgres

LIBRARY = "feishu-credentials"
APP_ID = WIKI.app_id
SECRET = "synthetic-app-secret"
PREFIX = f"/api/admin/directory-ingestion/{LIBRARY}"


def _actor(database: Postgres) -> tuple[IdentityStore, Principal]:
    identity = IdentityStore(database)
    identity.create_library(LIBRARY, "Synthetic Feishu credentials")
    identity.create_account("app-admin", "synthetic-app-password", admin=True)
    token = identity.sign_in("app-admin", "synthetic-app-password", "feishu-credentials")
    actor = identity.authenticate(token)
    assert actor is not None
    with database.transaction() as db:
        db.execute("INSERT INTO library_members VALUES (%s,%s)", (actor.id, LIBRARY))
    return identity, actor


def _remote(monkeypatch: pytest.MonkeyPatch, secret: str = SECRET) -> FakeFeishu:
    remote = FakeFeishu()

    def request(path: str, token: str, body: dict[str, str] | None, limit: int) -> bytes:
        if body is not None:
            assert path == "/auth/v3/tenant_access_token/internal"
            assert body == {"app_id": APP_ID, "app_secret": secret}
            body = {"app_id": APP_ID, "app_secret": "synthetic-secret"}
        return remote.request(path, token, body, limit)

    monkeypatch.setattr(feishu_credentials, "_request", request)
    return remote


def test_encrypted_save_restart_and_public_metadata(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity, actor = _actor(pg_database)
    _remote(monkeypatch)
    store = FeishuCredentials(pg_database, tmp_path / "originals")
    saved = store.save(actor, LIBRARY, APP_ID, SECRET)
    assert set(saved) == {"app_id", "updated_at"}
    assert store.catalog(actor, LIBRARY) == [saved]
    with pg_database.transaction() as db:
        row = db.execute("SELECT encrypted_app_secret FROM feishu_apps").fetchone()
        assert row is not None and SECRET not in row["encrypted_app_secret"]
    FeishuCredentials(pg_database, tmp_path / "originals").app(LIBRARY, APP_ID).verify()
    audits = identity.audits(
        actor,
        user_id=None,
        resource_type=None,
        resource_id=None,
        library_id=LIBRARY,
        before=None,
        limit=30,
    )
    assert any(row["action"] == "feishu.app.configure" for row in audits)
    assert SECRET not in str(audits) and SECRET not in str(saved)


@pytest.mark.parametrize("failure", ["invalid", "credentials", "network"])
def test_failed_update_retains_old_credentials(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch)
    store = FeishuCredentials(pg_database, tmp_path / "originals")
    original = store.save(actor, LIBRARY, APP_ID, SECRET)
    with monkeypatch.context() as patch:

        def failed(*_args: object) -> bytes:
            raise FeishuError("feishu_" + failure)

        patch.setattr(feishu_credentials, "_request", failed)
        with pytest.raises(ImportErrorResponse):
            store.save(
                actor, LIBRARY, APP_ID, "contains whitespace" if failure == "invalid" else SECRET
            )
    assert store.catalog(actor, LIBRARY) == [original]
    store.app(LIBRARY, APP_ID).verify()


@pytest.mark.parametrize("permission", ["member", "admin", "session", "public"])
def test_authorization_precedes_remote_verification(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, permission: str
) -> None:
    _, actor = _actor(pg_database)

    def forbidden(*_args: object) -> bytes:
        pytest.fail("Unauthorized configuration must not contact Feishu")

    monkeypatch.setattr(feishu_credentials, "_request", forbidden)
    store = FeishuCredentials(pg_database, tmp_path / "originals")
    with pg_database.transaction() as db:
        if permission == "member":
            db.execute("DELETE FROM library_members WHERE user_id=%s", (actor.id,))
        elif permission == "admin":
            db.execute("UPDATE users SET is_admin=false WHERE id=%s", (actor.id,))
        elif permission == "session":
            db.execute("DELETE FROM sessions WHERE user_id=%s", (actor.id,))
        else:
            db.execute("UPDATE libraries SET all_users=true WHERE id=%s", (LIBRARY,))
    error = ImportErrorResponse if permission == "public" else AccessDenied
    with pytest.raises(error):
        store.catalog(actor, LIBRARY)
    with pytest.raises(error):
        store.save(actor, LIBRARY, APP_ID, SECRET)
    assert not store.key_file.exists()


def test_authorization_rechecked_after_remote_verification(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, actor = _actor(pg_database)

    def revoked(*_args: object) -> bytes:
        with pg_database.transaction() as db:
            db.execute("DELETE FROM library_members WHERE user_id=%s", (actor.id,))
        return b'{"code":0,"tenant_access_token":"t-synthetic","expire":3600}'

    monkeypatch.setattr(feishu_credentials, "_request", revoked)
    store = FeishuCredentials(pg_database, tmp_path / "originals")
    with pytest.raises(AccessDenied):
        store.save(actor, LIBRARY, APP_ID, SECRET)
    assert not store.key_file.exists()


def test_missing_key_never_replaced_and_worker_never_falls_back(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    store = FeishuCredentials(pg_database, directory.originals)
    store.save(actor, LIBRARY, APP_ID, SECRET)
    collector = FeishuIngestion(directory, FakeFeishu().app())
    collector.create(
        actor, LIBRARY, "a" * 32, "Bound source", WIKI, interval=300, use_saved_app=True
    )
    store.key_file.unlink()
    with pytest.raises(FeishuError, match="feishu_credentials_key_missing"):
        store.app(LIBRARY, APP_ID)
    with pytest.raises(ImportErrorResponse, match="feishu_credentials_key_missing"):
        store.save(actor, LIBRARY, APP_ID, SECRET)
    assert not store.key_file.exists()
    assert collector.process_next()
    entry = directory.catalog(actor, LIBRARY)["feishu"][0]
    assert entry["error"] == "feishu_credentials_key_missing" and entry["batch"] is None


def test_api_save_binding_and_secret_errors_are_redacted(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.principal = actor
        return await call_next(request)

    class AdminOnly:
        def authorize(self, selected: Principal) -> None:
            directory.catalog(selected, LIBRARY)

    install_library_imports(app, AdminOnly(), {LIBRARY}, directory)  # type: ignore[arg-type]
    client = TestClient(app)
    url = PREFIX + "/feishu-apps/" + APP_ID
    config = {
        "name": "Bound source",
        "app_id": APP_ID,
        "kind": WIKI.kind,
        "root_token": WIKI.root_token,
        "web_host": WIKI.web_host,
        "readers_confirmed": True,
        "use_saved_app": True,
    }
    source_url = PREFIX + "/feishu/" + "a" * 32
    assert client.post(source_url, json=config).status_code == 409
    assert directory.catalog(actor, LIBRARY)["sources"] == []
    response = client.put(url, json={"app_secret": SECRET})
    assert response.status_code == 200, response.text
    assert SECRET not in response.text
    assert set(response.json()) == {"app_id", "updated_at"}
    assert client.get(PREFIX + "/feishu-apps").json()["apps"][0]["app_id"] == APP_ID
    for body in [
        {"app_secret": ""},
        {"app_secret": SECRET, "extra": SECRET},
        {"app_secret": SECRET * 100},
        {"app_secret": "secret with spaces"},
    ]:
        invalid = client.put(url, json=body)
        assert invalid.status_code in {422, 413}
        assert SECRET not in invalid.text and "secret with spaces" not in invalid.text
    assert client.post(source_url, json=config).status_code == 204
    assert client.post(source_url, json=config).status_code == 204
    assert client.post(source_url, json={**config, "use_saved_app": False}).status_code == 409
    legacy_url = PREFIX + "/feishu/" + "b" * 32
    assert client.post(legacy_url, json={**config, "use_saved_app": False}).status_code == 204
    assert client.post(legacy_url + "/app").status_code == 204
    assert client.post(legacy_url + "/app").status_code == 204
    assert client.post(PREFIX + "/feishu/" + "c" * 32 + "/app").status_code == 404
    with pg_database.transaction() as db:
        row = db.execute("SELECT credential_app_id FROM feishu_sources").fetchone()
        assert row is not None and row["credential_app_id"] == APP_ID


def test_existing_isolated_source_can_bind_without_changing_scope_or_restoring_access(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    worker = FeishuIngestion(directory, FakeFeishu().app())
    source = "a" * 32
    worker.create(actor, LIBRARY, source, "Existing source", WIKI, interval=300)
    worker.command(actor, LIBRARY, source, "isolate")
    with pytest.raises(ImportErrorResponse, match="feishu_app_not_configured"):
        worker.bind_app(actor, LIBRARY, source)
    worker.credentials.save(actor, LIBRARY, APP_ID, SECRET)
    worker.bind_app(actor, LIBRARY, source)
    worker.bind_app(actor, LIBRARY, source)
    with pg_database.transaction() as db:
        row = db.execute(
            "SELECT app_id,root_token,isolated,access_rechecked,credential_app_id "
            "FROM feishu_sources"
        ).fetchone()
        assert row == {
            "app_id": APP_ID,
            "root_token": WIKI.root_token,
            "isolated": True,
            "access_rechecked": False,
            "credential_app_id": APP_ID,
        }
    worker.command(actor, LIBRARY, source, "sync")
    assert worker.process_next()
    entry = directory.catalog(actor, LIBRARY)["feishu"][0]
    assert entry["isolated"] and entry["access_rechecked"] and entry["use_saved_app"]
    assert entry["app_id"] == APP_ID


def test_binding_rejects_active_lease_and_revoked_membership(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    worker = FeishuIngestion(directory, FakeFeishu().app())
    worker.credentials.save(actor, LIBRARY, APP_ID, SECRET)
    source = "a" * 32
    worker.create(actor, LIBRARY, source, "Existing source", WIKI, interval=300)
    with pg_database.transaction() as db:
        db.execute("UPDATE feishu_sources SET lease_until=clock_timestamp() + interval '1 minute'")
    with pytest.raises(ImportErrorResponse, match="feishu_source_busy"):
        worker.bind_app(actor, LIBRARY, source)
    with pg_database.transaction() as db:
        assert db.execute("SELECT credential_app_id FROM feishu_sources").fetchone() == {
            "credential_app_id": None
        }
        db.execute("UPDATE feishu_sources SET lease_until=NULL")
        db.execute("DELETE FROM library_members WHERE user_id=%s", (actor.id,))
    with pytest.raises(AccessDenied):
        worker.bind_app(actor, LIBRARY, source)


def test_binding_is_library_scoped(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity, actor = _actor(pg_database)
    _remote(monkeypatch)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    store = FeishuCredentials(pg_database, directory.originals)
    store.save(actor, LIBRARY, APP_ID, SECRET)
    other = "other-private"
    identity.create_library(other, "Other library")
    with pg_database.transaction() as db:
        db.execute("INSERT INTO library_members VALUES (%s,%s)", (actor.id, other))
    assert store.catalog(actor, other) == []
    with pytest.raises(ImportErrorResponse, match="feishu_app_not_configured"):
        FeishuIngestion(directory, FakeFeishu().app()).create(
            actor, other, "a" * 32, "Other source", WIKI, interval=300, use_saved_app=True
        )
    assert directory.catalog(actor, other)["sources"] == []


def test_worker_loads_rotation_without_restart_and_preserves_legacy_source(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    store = FeishuCredentials(pg_database, directory.originals)
    store.save(actor, LIBRARY, APP_ID, SECRET)
    legacy = FakeFeishu()
    worker = FeishuIngestion(directory, legacy.app())
    worker.create(actor, LIBRARY, "a" * 32, "Bound", WIKI, interval=300, use_saved_app=True)
    assert worker.process_next()
    assert directory.catalog(actor, LIBRARY)["feishu"][0]["captured_revision"]
    rotated = _remote(monkeypatch, "synthetic-rotated-secret")
    store.save(actor, LIBRARY, APP_ID, "synthetic-rotated-secret")
    worker.command(actor, LIBRARY, "a" * 32, "sync")
    assert worker.process_next()
    assert rotated.calls["/auth/v3/tenant_access_token/internal"] == 2
    assert not legacy.calls
    worker.create(actor, LIBRARY, "b" * 32, "Legacy", WIKI, interval=300)
    assert worker.process_next()
    assert legacy.calls["/auth/v3/tenant_access_token/internal"] == 1
    assert rotated.calls["/auth/v3/tenant_access_token/internal"] == 2
    with pg_database.transaction() as db:
        row = db.execute(
            "SELECT credential_app_id FROM feishu_sources WHERE source_id=%s", ("b" * 32,)
        ).fetchone()
        assert row is not None and row["credential_app_id"] is None


@pytest.mark.parametrize("app_id,secret", [("bad/id", SECRET), (APP_ID, ""), (APP_ID, "x" * 513)])
def test_invalid_credentials_do_not_contact_remote(
    pg_database: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_id: str, secret: str
) -> None:
    _, actor = _actor(pg_database)

    def forbidden(*_args: object) -> bytes:
        pytest.fail("Invalid credentials must not contact Feishu")

    monkeypatch.setattr(feishu_credentials, "_request", forbidden)
    store = FeishuCredentials(pg_database, tmp_path / "originals")
    with pytest.raises(ImportErrorResponse, match="invalid_feishu_credentials"):
        store.save(actor, LIBRARY, app_id, secret)
    assert not store.key_file.exists()
