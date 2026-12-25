"""Library-scoped, encrypted GitHub App credentials for service-side signing."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from zhrag.github_app import GitHubApp, GitHubError, _b64, _request
from zhrag.identity import AuditEvent, Principal, require_library, require_session
from zhrag.io_utils import create_private_bytes, read_bytes
from zhrag.library_imports import ImportErrorResponse

if TYPE_CHECKING:
    from zhrag.postgres import DatabaseSession, Postgres

MAX_PRIVATE_KEY_BYTES = 16 * 1024


def _private_key(raw: bytes) -> rsa.RSAPrivateKey:
    try:
        if not raw or len(raw) > MAX_PRIVATE_KEY_BYTES:
            raise ValueError
        key = serialization.load_pem_private_key(raw, password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise ValueError
        return key
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise ImportErrorResponse("invalid_github_private_key") from None


def _jwt(app_id: int, key: rsa.RSAPrivateKey) -> str:
    now = int(time.time())
    claims = json.dumps({"iat": now - 60, "exp": now + 480, "iss": str(app_id)}).encode()
    message = _b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + _b64(claims)
    signature = key.sign(message, padding.PKCS1v15(), hashes.SHA256())
    return (message + b"." + _b64(signature)).decode("ascii")


class GitHubCredentials:
    def __init__(self, database: Postgres, originals: Path):
        self.database = database
        root = os.environ.get("ZHRAG_GITHUB_CREDENTIALS_DIR")
        self.directory = (
            Path(root) if root else originals.with_name(originals.name + "-github-credentials")
        )
        self.key_file = self.directory / "encryption.key"

    @staticmethod
    def _authorize(db: DatabaseSession, actor: Principal, library: str) -> None:
        require_session(db, actor, admin=True)
        require_library(db, actor.id, library, allow_isolated=True)
        row = db.execute("SELECT all_users FROM libraries WHERE id=%s", (library,)).fetchone()
        if not row or row["all_users"]:
            raise ImportErrorResponse("github_private_library_required", 409)

    def _cipher(self, *, create: bool = False) -> Fernet:
        try:
            if not self.key_file.exists() and create:
                with self.database.transaction() as db:
                    if db.execute("SELECT 1 FROM github_apps LIMIT 1").fetchone():
                        raise ImportErrorResponse("github_credentials_key_missing", 503)
                create_private_bytes(self.key_file, Fernet.generate_key())
            return Fernet(read_bytes(self.key_file))
        except (OSError, ValueError):
            raise ImportErrorResponse("github_credentials_key_missing", 503) from None

    def catalog(self, actor: Principal, library: str) -> list[dict[str, Any]]:
        with self.database.transaction() as db:
            self._authorize(db, actor, library)
            return list(
                db.execute(
                    "SELECT app_id,name,fingerprint,updated_at FROM github_apps "
                    "WHERE library_id=%s ORDER BY name,app_id",
                    (library,),
                )
            )

    def save(self, actor: Principal, library: str, app_id: int, raw: bytes) -> dict[str, Any]:
        with self.database.transaction() as db:
            self._authorize(db, actor, library)
        key = _private_key(raw)
        try:
            app = _request("/app", _jwt(app_id, key), None)
            if type(app.get("id")) is not int or app["id"] != app_id:
                raise GitHubError("github_app_mismatch")
        except GitHubError as exc:
            code = (
                "github_app_mismatch"
                if exc.code
                in {
                    "github_credentials",
                    "github_access_unverified",
                    "github_app_mismatch",
                }
                else exc.code
            )
            raise ImportErrorResponse(code, 400) from None
        name = app.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= 150:
            raise ImportErrorResponse("github_invalid_response")
        public = key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        fingerprint = "SHA256:" + base64.b64encode(hashlib.sha256(public).digest()).decode().rstrip(
            "="
        )
        with self.database.transaction() as db:
            self._authorize(db, actor, library)
            encrypted = self._cipher(create=True).encrypt(raw).decode("ascii")
            result = db.execute(
                """INSERT INTO github_apps
                (library_id,app_id,name,fingerprint,encrypted_private_key)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT (library_id,app_id) DO UPDATE SET
                name=excluded.name,fingerprint=excluded.fingerprint,
                encrypted_private_key=excluded.encrypted_private_key,updated_at=clock_timestamp()
                RETURNING app_id,name,fingerprint,updated_at""",
                (library, app_id, name, fingerprint, encrypted),
            ).fetchone()
            AuditEvent(
                "github.app.configure",
                "github_app",
                str(app_id),
                str(app_id),
                actor.id,
                library_id=library,
            ).write(db)
        assert result is not None
        return dict(result)

    def jwt(self, library: str, app_id: int) -> str:
        try:
            with self.database.transaction() as db:
                row = db.execute(
                    "SELECT encrypted_private_key FROM github_apps "
                    "WHERE library_id=%s AND app_id=%s",
                    (library, app_id),
                ).fetchone()
            if not row:
                raise ValueError
            raw = self._cipher().decrypt(row["encrypted_private_key"].encode("ascii"))
            return _jwt(app_id, _private_key(raw))
        except (ValueError, InvalidToken, ImportErrorResponse):
            raise GitHubError("github_credentials", isolate=True) from None

    def app(self, library: str, app_id: int) -> GitHubApp:
        return GitHubApp(lambda: self.jwt(library, app_id))
