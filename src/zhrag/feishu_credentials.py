"""Library-scoped, encrypted Feishu custom-app credentials."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryptography.fernet import Fernet, InvalidToken

from zhrag.feishu_app import FeishuApp, FeishuError, _request, identifier
from zhrag.identity import AuditEvent, Principal, require_library, require_session
from zhrag.io_utils import create_private_bytes, read_bytes
from zhrag.library_imports import ImportErrorResponse

if TYPE_CHECKING:
    from zhrag.postgres import DatabaseSession, Postgres

MAX_APP_SECRET_LENGTH = 512


class FeishuCredentials:
    def __init__(self, database: Postgres, originals: Path):
        self.database = database
        root = os.environ.get("ZHRAG_FEISHU_CREDENTIALS_DIR")
        self.directory = (
            Path(root) if root else originals.with_name(originals.name + "-feishu-credentials")
        )
        self.key_file = self.directory / "encryption.key"

    @staticmethod
    def _authorize(db: DatabaseSession, actor: Principal, library: str) -> None:
        require_session(db, actor, admin=True)
        require_library(db, actor.id, library, allow_isolated=True)
        row = db.execute("SELECT all_users FROM libraries WHERE id=%s", (library,)).fetchone()
        if not row or row["all_users"]:
            raise ImportErrorResponse("feishu_private_library_required", 409)

    def _cipher(self, *, create: bool = False) -> Fernet:
        try:
            if not self.key_file.exists() and create:
                with self.database.transaction() as db:
                    if db.execute("SELECT 1 FROM feishu_apps LIMIT 1").fetchone():
                        raise ImportErrorResponse("feishu_credentials_key_missing", 503)
                create_private_bytes(self.key_file, Fernet.generate_key())
            return Fernet(read_bytes(self.key_file))
        except (OSError, ValueError):
            raise ImportErrorResponse("feishu_credentials_key_missing", 503) from None

    def catalog(self, actor: Principal, library: str) -> list[dict[str, Any]]:
        with self.database.transaction() as db:
            self._authorize(db, actor, library)
            return list(
                db.execute(
                    "SELECT app_id,updated_at FROM feishu_apps WHERE library_id=%s ORDER BY app_id",
                    (library,),
                )
            )

    def save(self, actor: Principal, library: str, app_id: str, secret: str) -> dict[str, Any]:
        with self.database.transaction() as db:
            self._authorize(db, actor, library)
        try:
            identifier(app_id)
            if not re.fullmatch(r"[!-~]{1,512}", secret):
                raise ValueError
        except (TypeError, ValueError):
            raise ImportErrorResponse("invalid_feishu_credentials") from None
        try:
            FeishuApp(app_id, secret, transport=_request).verify()
        except FeishuError as exc:
            raise ImportErrorResponse(exc.code, 400) from None
        with self.database.transaction() as db:
            self._authorize(db, actor, library)
            encrypted = self._cipher(create=True).encrypt(secret.encode("utf-8")).decode("ascii")
            result = db.execute(
                """INSERT INTO feishu_apps (library_id,app_id,encrypted_app_secret)
                VALUES (%s,%s,%s) ON CONFLICT (library_id,app_id) DO UPDATE SET
                encrypted_app_secret=excluded.encrypted_app_secret,updated_at=clock_timestamp()
                RETURNING app_id,updated_at""",
                (library, app_id, encrypted),
            ).fetchone()
            AuditEvent(
                "feishu.app.configure", "feishu_app", app_id, app_id, actor.id, library_id=library
            ).write(db)
        assert result is not None
        return dict(result)

    def app(self, library: str, app_id: str) -> FeishuApp:
        try:
            with self.database.transaction() as db:
                row = db.execute(
                    "SELECT encrypted_app_secret FROM feishu_apps "
                    "WHERE library_id=%s AND app_id=%s",
                    (library, app_id),
                ).fetchone()
            if not row:
                raise FeishuError("feishu_credentials", isolate=True)
            secret = (
                self._cipher().decrypt(row["encrypted_app_secret"].encode("ascii")).decode("utf-8")
            )
            return FeishuApp(app_id, secret, transport=_request)
        except ImportErrorResponse as exc:
            raise FeishuError(exc.code) from None
        except (ValueError, InvalidToken):
            raise FeishuError("feishu_credentials", isolate=True) from None
