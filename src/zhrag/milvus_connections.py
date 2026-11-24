"""Resolve persistent Milvus locators through deployment-local connection settings."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from zhrag.io_utils import read_json
from zhrag.store import MilvusConfig

_MANAGED_PREFIX = "milvus://"
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")


def normalize_milvus_locator(value: str) -> str:
    if value.startswith(_MANAGED_PREFIX):
        if not _NAME.fullmatch(value.removeprefix(_MANAGED_PREFIX)):
            raise ValueError("invalid named Milvus locator")
        return value
    if "://" not in value:
        if not value.strip():
            raise ValueError("Milvus locator is required")
        return str(Path(value).resolve())
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Milvus URL must be an HTTP(S) endpoint without credentials")
    return value.rstrip("/")


@dataclass(frozen=True, slots=True)
class MilvusConnection:
    uri: str
    database: str = "default"
    token_env: str | None = None

    def config(self, collection: str, width: int) -> MilvusConfig:
        token = os.environ.get(self.token_env) if self.token_env else None
        if self.token_env and not token:
            raise ValueError("configured Milvus credential is missing")
        return MilvusConfig(
            self.uri,
            collection,
            width,
            token=token,
            database=self.database,
            timeout=5 if "://" in self.uri else None,
        )


@dataclass(frozen=True, slots=True)
class MilvusConnections:
    entries: Mapping[str, MilvusConnection]

    @classmethod
    def read(cls, path: Path | None) -> MilvusConnections:
        if path is None:
            return cls({})
        raw = read_json(path)
        if not isinstance(raw, dict):
            raise ValueError("Milvus connections must be a JSON object")
        entries = {}
        for locator, row in raw.items():
            key = normalize_milvus_locator(locator)
            if (
                key in entries
                or not isinstance(row, dict)
                or set(row) - {"uri", "database", "token_env"}
            ):
                raise ValueError("invalid or duplicate Milvus connection")
            value = row.get("uri")
            database = row.get("database", "default")
            token = row.get("token_env")
            if (
                not isinstance(value, str)
                or not value.strip()
                or value.startswith(_MANAGED_PREFIX)
                or not isinstance(database, str)
                or not _NAME.fullmatch(database)
                or (
                    token is not None
                    and (not isinstance(token, str) or not _ENV_NAME.fullmatch(token))
                )
            ):
                raise ValueError("invalid Milvus endpoint, database or credential variable")
            uri = normalize_milvus_locator(
                str(path.parent / value) if "://" not in value else value,
            )
            entries[key] = MilvusConnection(uri, database, token)
        return cls(entries)

    @classmethod
    def from_env(cls) -> MilvusConnections:
        path = os.environ.get("ZHRAG_MILVUS_CONNECTIONS")
        return cls.read(Path(path) if path else None)

    def resolve(self, locator: str, *, require_mapping: bool = False) -> MilvusConnection:
        key = normalize_milvus_locator(locator)
        if connection := self.entries.get(key):
            return connection
        if require_mapping or key.startswith(_MANAGED_PREFIX):
            raise ValueError("Milvus locator is missing from the deployment configuration")
        return MilvusConnection(key)
