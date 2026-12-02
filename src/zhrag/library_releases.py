"""PostgreSQL's immutable release registry and transactional publication commands."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from zhrag.identity import AuditEvent, Principal, require_ingestion_access, require_library
from zhrag.index_publication import (
    DENSE_WIDTH,
    investigation_snapshot,
    parse_artifacts,
    verify_publication,
)
from zhrag.ingest import IngestState
from zhrag.investigation_store import fingerprint, json_text
from zhrag.io_utils import read_json
from zhrag.lexical import SparseIndex
from zhrag.milvus_connections import MilvusConnections, normalize_milvus_locator
from zhrag.postgres import DatabaseSession, Postgres
from zhrag.store import MilvusStore

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")


@dataclass(frozen=True, slots=True)
class Release:
    uri: str
    collection: str
    snapshot: str
    manifest: str
    vocabulary: str

    def artifacts(self) -> tuple[IngestState, SparseIndex]:
        state, index = parse_artifacts(json.loads(self.manifest), json.loads(self.vocabulary))
        if (
            state.collection_name != self.collection
            or investigation_snapshot(state) != self.snapshot
        ):
            raise ValueError("registered release fingerprint does not match its artifacts")
        return state, index


@dataclass(frozen=True, slots=True)
class ReleaseState:
    version: str | None
    previous_version: str | None
    generation: int


def read_release(directory: Path, uri: str) -> Release:
    uri = normalize_milvus_locator(uri)
    manifest = read_json(directory / "state.json")
    vocabulary = read_json(directory / "sparse_index.json")
    state, _ = parse_artifacts(manifest, vocabulary)
    return Release(
        uri,
        state.collection_name,
        investigation_snapshot(state),
        json_text(manifest),
        json_text(vocabulary),
    )


def verify_release(release: Release, *, alias: str | None = None) -> None:
    state, index = release.artifacts()
    connection = MilvusConnections.from_env().resolve(release.uri)
    with MilvusStore(connection.config(release.collection, DENSE_WIDTH)) as store:
        if alias is not None and store.alias_target(alias) != state.collection_name:
            raise ValueError("Milvus alias does not match the initial manifest")
        verify_publication(store, state, index)


class ReleaseRegistry:
    def __init__(self, database: Postgres):
        self.database = database

    def active(self, library: str) -> ReleaseState:
        with self.database.transaction() as db:
            return self._state(db, library)

    @staticmethod
    def _state(db: DatabaseSession, library: str, *, lock: bool = False) -> ReleaseState:
        query = (
            "SELECT active_release, previous_release, release_generation FROM libraries WHERE id=%s"
        )
        row = db.execute(query + (" FOR NO KEY UPDATE" if lock else ""), (library,)).fetchone()
        if row is None:
            raise ValueError("unknown library")
        return ReleaseState(
            row["active_release"], row["previous_release"], row["release_generation"]
        )

    def version_for_snapshot(self, library: str, snapshot: str) -> str | None:
        with self.database.transaction() as db:
            row = db.execute(
                "SELECT version FROM library_releases WHERE library_id=%s AND snapshot=%s",
                (library, snapshot),
            ).fetchone()
            return None if row is None else str(row["version"])

    def collection_locators(self, collection: str) -> list[str]:
        with self.database.transaction() as db:
            return [
                str(row["milvus_uri"])
                for row in db.execute(
                    "SELECT milvus_uri FROM library_releases WHERE collection_name=%s",
                    (collection,),
                )
            ]

    def get(self, library: str, version: str) -> Release:
        release = self.find(library, version)
        if release is None:
            raise ValueError("unknown library version")
        return release

    def find(self, library: str, version: str) -> Release | None:
        with self.database.transaction() as db:
            row = db.execute(
                """SELECT milvus_uri, collection_name, snapshot, document_manifest, sparse_index
                FROM library_releases WHERE library_id=%s AND version=%s""",
                (library, version),
            ).fetchone()
            return None if row is None else Release(*row.values())

    @staticmethod
    def _prepare(db: DatabaseSession, library: str, version: str, release: Release) -> bool:
        values = (
            release.uri,
            release.collection,
            release.snapshot,
            release.manifest,
            release.vocabulary,
        )
        inserted = db.execute(
            """INSERT INTO library_releases
            (library_id, version, milvus_uri, collection_name, snapshot,
             document_manifest, sparse_index)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (library_id, version) DO NOTHING RETURNING version""",
            (library, version, *values),
        ).fetchone()
        if inserted is not None:
            return True
        row = db.execute(
            """SELECT milvus_uri, collection_name, snapshot, document_manifest, sparse_index
            FROM library_releases WHERE library_id=%s AND version=%s""",
            (library, version),
        ).fetchone()
        if row is None or tuple(row.values()) != values:
            raise ValueError("library version already identifies a different release")
        return False

    def prepare(self, actor: Principal, library: str, version: str, release: Release) -> None:
        if not _ID.fullmatch(version):
            raise ValueError("invalid library version")
        with self.database.transaction() as db:
            require_ingestion_access(db, actor, library, lock=True)
            self._state(db, library, lock=True)
            if self._prepare(db, library, version, release):
                AuditEvent(
                    "library.prepare",
                    "library_release",
                    version,
                    version,
                    actor.id,
                    library_id=library,
                ).write(db)

    def switch(
        self,
        actor: Principal,
        library: str,
        action: str,
        request_id: str,
        expected: ReleaseState,
        *,
        version: str | None = None,
        initial: Release | None = None,
        require_membership: bool = False,
        on_switch: Callable[[DatabaseSession, str], None] | None = None,
    ) -> ReleaseState:
        if not _ID.fullmatch(request_id) or (version is not None and not _ID.fullmatch(version)):
            raise ValueError("invalid version or request ID")
        request = json_text(
            {
                "actor": actor.id,
                "action": action,
                "version": version,
                "expected": expected.version,
                "generation": expected.generation,
                "initial": fingerprint([initial.manifest, initial.vocabulary]) if initial else None,
                "initial_uri": initial.uri if initial else None,
            }
        )
        with self.database.transaction() as db:
            require_ingestion_access(db, actor, library, lock=True)
            if require_membership:
                require_library(db, actor.id, library)
            current = self._state(db, library, lock=True)
            replay = db.execute(
                "SELECT request, version, previous_version, generation "
                "FROM library_release_commands "
                "WHERE library_id=%s AND request_id=%s",
                (library, request_id),
            ).fetchone()
            if replay is not None:
                if replay["request"] != request:
                    raise ValueError("idempotency_conflict")
                return ReleaseState(
                    replay["version"], replay["previous_version"], replay["generation"]
                )
            if (expected.version, expected.generation) != (current.version, current.generation):
                raise ValueError("stale_library_release")
            target = version
            if action == "register" and current.version is None and version and initial:
                self._prepare(db, library, version, initial)
            elif action == "rollback" and initial is None:
                if version is not None and version != current.previous_version:
                    raise ValueError("stale_library_release")
                target = current.previous_version
            elif action != "activate" or current.version is None or initial is not None:
                raise ValueError("invalid release transition")
            if target is None or target == current.version:
                raise ValueError("release transition requires a different prepared version")
            if not db.execute(
                "SELECT 1 FROM library_releases WHERE library_id=%s AND version=%s",
                (library, target),
            ).fetchone():
                raise ValueError("unknown library version")
            if on_switch is not None:
                on_switch(db, target)
            next_generation = current.generation + 1
            db.execute(
                "UPDATE libraries SET active_release=%s, previous_release=%s, "
                "release_generation=%s "
                "WHERE id=%s",
                (target, current.version, next_generation, library),
            )
            AuditEvent(
                f"library.{action}",
                "library_release",
                request_id,
                target,
                actor.id,
                library_id=library,
            ).write(db)
            db.execute(
                """INSERT INTO library_release_commands
                (library_id, request_id, request, version, previous_version, generation)
                VALUES (%s,%s,%s,%s,%s,%s)""",
                (library, request_id, request, target, current.version, next_generation),
            )
            return ReleaseState(target, current.version, next_generation)
