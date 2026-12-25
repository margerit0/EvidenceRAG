"""Synthetic keys verify web configuration, privacy, binding and worker recovery."""

from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING, Any

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from test_github_ingestion import SCOPE, FakeGitHub
from zhrag import github_credentials
from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.github_app import GitHubApp, GitHubError
from zhrag.github_credentials import GitHubCredentials, _private_key
from zhrag.github_ingestion import GitHubIngestion
from zhrag.identity import AccessDenied, IdentityStore
from zhrag.library_imports import ImportErrorResponse
from zhrag.library_releases import ReleaseRegistry
from zhrag.service.library_imports import install_library_imports

if TYPE_CHECKING:
    from pathlib import Path

    from zhrag.identity import Principal
    from zhrag.postgres import Postgres

LIBRARY = "github-credentials"
APP_ID = 37
PREFIX = f"/api/admin/directory-ingestion/{LIBRARY}"


@pytest.fixture
def private_key() -> bytes:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _actor(database: Postgres) -> tuple[IdentityStore, Principal]:
    identity = IdentityStore(database)
    identity.create_library(LIBRARY, "Synthetic app credentials")
    identity.create_account("app-admin", "synthetic-app-password", admin=True)
    token = identity.sign_in("app-admin", "synthetic-app-password", "test-app-credentials")
    actor = identity.authenticate(token)
    assert actor is not None
    with database.transaction() as db:
        db.execute("INSERT INTO library_members VALUES (%s,%s)", (actor.id, LIBRARY))
    return identity, actor


def _verify_jwt(token: str, raw: bytes) -> dict[str, Any]:
    header, claims, signature = token.split(".")
    _private_key(raw).public_key().verify(
        base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)),
        (header + "." + claims).encode(),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    result: dict[str, Any] = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
    return result


def _remote(monkeypatch: pytest.MonkeyPatch, raw: bytes) -> None:
    def request(path: str, token: str, body: dict[str, Any] | None) -> dict[str, Any]:
        assert path == "/app" and body is None
        assert _verify_jwt(token, raw)["iss"] == str(APP_ID)
        return {"id": APP_ID, "name": "Synthetic App"}

    monkeypatch.setattr(github_credentials, "_request", request)


def test_encrypted_save_restart_and_no_secret_in_metadata(
    pg_database: Postgres,
    tmp_path: Path,
    private_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity, actor = _actor(pg_database)
    _remote(monkeypatch, private_key)
    store = GitHubCredentials(pg_database, tmp_path / "originals")
    saved = store.save(actor, LIBRARY, APP_ID, private_key)
    assert set(saved) == {"app_id", "name", "fingerprint", "updated_at"}
    assert saved["name"] == "Synthetic App"
    assert saved["fingerprint"].startswith("SHA256:")
    assert store.catalog(actor, LIBRARY) == [saved]
    with pg_database.transaction() as db:
        row = db.execute("SELECT encrypted_private_key FROM github_apps").fetchone()
        assert row is not None
        assert "PRIVATE KEY" not in row["encrypted_private_key"]
        assert private_key.decode() not in row["encrypted_private_key"]
    restarted = GitHubCredentials(pg_database, tmp_path / "originals")
    claims = _verify_jwt(restarted.jwt(LIBRARY, APP_ID), private_key)
    assert claims["iss"] == str(APP_ID)
    assert 0 < claims["exp"] - claims["iat"] <= 600
    audits = identity.audits(
        actor,
        user_id=None,
        resource_type=None,
        resource_id=None,
        library_id=LIBRARY,
        before=None,
        limit=30,
    )
    assert any(row["action"] == "github.app.configure" for row in audits)
    assert private_key.decode() not in str(audits)


@pytest.mark.parametrize("failure", ["invalid", "mismatch", "network"])
def test_failed_update_retains_previous_configuration(
    pg_database: Postgres,
    tmp_path: Path,
    private_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch, private_key)
    store = GitHubCredentials(pg_database, tmp_path / "originals")
    original = store.save(actor, LIBRARY, APP_ID, private_key)
    if failure == "mismatch":
        monkeypatch.setattr(
            github_credentials, "_request", lambda *_args: {"id": 38, "name": "Other"}
        )
    elif failure == "network":

        def failed(*_args: object) -> dict[str, Any]:
            raise GitHubError("github_network")

        monkeypatch.setattr(github_credentials, "_request", failed)
    with pytest.raises(ImportErrorResponse):
        store.save(
            actor,
            LIBRARY,
            APP_ID,
            b"synthetic-invalid-pem" if failure == "invalid" else private_key,
        )
    assert store.catalog(actor, LIBRARY) == [original]
    assert _verify_jwt(store.jwt(LIBRARY, APP_ID), private_key)["iss"] == str(APP_ID)


def test_member_and_live_session_rechecked_before_read_or_upload(
    pg_database: Postgres,
    tmp_path: Path,
    private_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, actor = _actor(pg_database)

    def forbidden(*_args: object) -> dict[str, Any]:
        pytest.fail("Unauthorized uploads must not contact GitHub")

    monkeypatch.setattr(github_credentials, "_request", forbidden)
    store = GitHubCredentials(pg_database, tmp_path / "originals")
    with pg_database.transaction() as db:
        db.execute("DELETE FROM library_members WHERE user_id=%s", (actor.id,))
    with pytest.raises(AccessDenied):
        store.catalog(actor, LIBRARY)
    with pytest.raises(AccessDenied):
        store.save(actor, LIBRARY, APP_ID, private_key)
    assert not store.key_file.exists()
    with pg_database.transaction() as db:
        db.execute("INSERT INTO library_members VALUES (%s,%s)", (actor.id, LIBRARY))
        db.execute("UPDATE users SET is_admin=false WHERE id=%s", (actor.id,))
    with pytest.raises(AccessDenied):
        store.save(actor, LIBRARY, APP_ID, private_key)


def test_missing_master_key_never_replaced(
    pg_database: Postgres,
    tmp_path: Path,
    private_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch, private_key)
    store = GitHubCredentials(pg_database, tmp_path / "originals")
    store.save(actor, LIBRARY, APP_ID, private_key)
    store.key_file.unlink()
    with pytest.raises(GitHubError, match="github_credentials"):
        store.jwt(LIBRARY, APP_ID)
    with pytest.raises(ImportErrorResponse, match="github_credentials_key_missing"):
        store.save(actor, LIBRARY, APP_ID, private_key)
    assert not store.key_file.exists()


def test_api_upload_binding_and_worker_uses_saved_key(
    pg_database: Postgres,
    tmp_path: Path,
    private_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, actor = _actor(pg_database)
    _remote(monkeypatch, private_key)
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
    response = client.put(
        PREFIX + f"/github-apps/{APP_ID}", json={"private_key": private_key.decode()}
    )
    assert response.status_code == 200, response.text
    assert "PRIVATE KEY" not in response.text
    assert client.get(PREFIX + "/github-apps").json()["apps"][0]["app_id"] == APP_ID
    invalid = client.put(
        PREFIX + f"/github-apps/{APP_ID}", json={"private_key": "secret-invalid-pem"}
    )
    assert invalid.status_code == 422
    assert "secret-invalid-pem" not in invalid.text
    source = "a" * 32
    config = {
        "name": "Configured app source",
        "app_id": APP_ID,
        "installation": SCOPE.installation,
        "repository_id": SCOPE.repository_id,
        "owner": SCOPE.owner,
        "repository": SCOPE.repository,
        "branch": SCOPE.branch,
        "directory": SCOPE.directory,
        "readers_confirmed": True,
    }
    assert client.post(PREFIX + f"/github/{source}", json=config).status_code == 204
    assert client.post(PREFIX + f"/github/{source}", json=config).status_code == 204
    assert (
        client.post(PREFIX + f"/github/{source}", json={**config, "app_id": None}).status_code
        == 409
    )
    remote = FakeGitHub()
    commit = remote.commit("saved-app", {"policy.md": b"# Synthetic configured App source."})

    def configured(self: GitHubCredentials, library: str, app_id: int) -> GitHubApp:
        def request(path: str, token: str, body: dict[str, Any] | None) -> dict[str, Any]:
            if body is not None:
                assert _verify_jwt(token, private_key)["iss"] == str(APP_ID)
            return remote.request(path, "synthetic-app-jwt" if body is not None else token, body)

        return GitHubApp(lambda: self.jwt(library, app_id), transport=request)

    monkeypatch.setattr(GitHubCredentials, "app", configured)
    assert GitHubIngestion(directory, remote.app()).process_next()
    assert directory.catalog(actor, LIBRARY)["github"][0]["captured_commit"] == commit
    assert directory.catalog(actor, LIBRARY)["github"][0]["app_id"] == APP_ID


def test_credentials_cannot_be_bound_from_another_library(
    pg_database: Postgres,
    tmp_path: Path,
    private_key: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity, actor = _actor(pg_database)
    _remote(monkeypatch, private_key)
    directory = DirectoryIngestion(ReleaseRegistry(pg_database), tmp_path / "originals")
    store = GitHubCredentials(pg_database, directory.originals)
    store.save(actor, LIBRARY, APP_ID, private_key)
    other = "other-private"
    identity.create_library(other, "Other synthetic library")
    with pg_database.transaction() as db:
        db.execute("INSERT INTO library_members VALUES (%s,%s)", (actor.id, other))
    assert store.catalog(actor, other) == []
    with pytest.raises(ImportErrorResponse, match="github_app_not_configured"):
        GitHubIngestion(directory, GitHubApp(lambda: "unused")).create(
            actor,
            other,
            "b" * 32,
            "Other source",
            SCOPE,
            interval=300,
            app_id=APP_ID,
        )


@pytest.mark.parametrize("raw", [b"", b"not-a-private-key", b"x" * (16 * 1024 + 1)])
def test_private_key_validation(raw: bytes) -> None:
    with pytest.raises(ImportErrorResponse, match="invalid_github_private_key"):
        _private_key(raw)
