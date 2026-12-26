"""Prepare a complete knowledge library version from a bounded batch of text files."""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime
from itertools import batched
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from zhrag.access_control import access_control
from zhrag.identity import (
    AccessDenied,
    AuditEvent,
    Principal,
    library_isolated,
    require_ingestion_access,
    require_library,
    require_session,
)
from zhrag.index_publication import (
    DENSE_WIDTH,
    DOCUMENT_EMBEDDING_PROFILE,
    EMBEDDING_MODEL,
    investigation_snapshot,
    verify_physical_count,
    verify_publication,
)
from zhrag.ingest import (
    DocumentPlan,
    IngestState,
    ManifestDocument,
    Scope,
    chunker_fingerprint,
    git_blob_sha1,
    plan_document,
    scope_fingerprint,
    state_payload,
)
from zhrag.investigation_store import fingerprint, json_text
from zhrag.lexical import BM25Params, build_sparse_index
from zhrag.lexical.sparse import SparseBuild, sparse_index_payload
from zhrag.library_releases import Release, ReleaseRegistry, ReleaseState
from zhrag.milvus_connections import MilvusConnection, MilvusConnections
from zhrag.postgres import DatabaseSession
from zhrag.store import ChunkRecord, MilvusStore, Passage

if TYPE_CHECKING:
    from zhrag.providers.embedding import EmbeddingClient

MAX_FILES = 10
MAX_FILE_BYTES = 128 * 1024
MAX_TOTAL_BYTES = 512 * 1024
MAX_NEW_CHUNKS = 300
PERSONAL_LIBRARY_SCOPE = scope_fingerprint(Scope(include_collections=frozenset({"upload"})))
_DRAFT = re.compile(r"import-[0-9a-f]{32}")
_INVALID_NAME = re.compile(r'[/\\<>:"|?*\x00-\x1f\x7f]')
_CONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ImportErrorResponse(Exception):
    def __init__(
        self,
        code: str,
        status: int = 422,
        filename: str | None = None,
        *,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(code)
        self.code = code
        self.status = status
        self.filename = filename
        self.details = details


@dataclass(frozen=True, slots=True)
class ImportedFile:
    name: str
    text: str


def _text_bytes(name: str, text: str) -> bytes:
    try:
        raw = text.removeprefix("\ufeff").encode("utf-8")
    except UnicodeError:
        raise ImportErrorResponse("invalid_text", filename=name) from None
    if len(raw) > MAX_FILE_BYTES:
        raise ImportErrorResponse("file_too_large", 413, name)
    return raw


def plan_import_text(
    name: str,
    text: str,
    *,
    namespace: str,
    identity: str,
    original_sha256: str,
    revision_id: str | None = None,
    blocks: Sequence[str] | None = None,
    source_url: str = "",
) -> DocumentPlan:
    return _plan_import_bytes(
        name,
        _text_bytes(name, text) if blocks is None else text.encode("utf-8"),
        namespace=namespace,
        identity=identity,
        original_sha256=original_sha256,
        revision_id=revision_id,
        blocks=blocks,
        source_url=source_url,
    )


def _plan_import_bytes(
    name: str,
    raw: bytes,
    *,
    namespace: str,
    identity: str,
    original_sha256: str | None = None,
    revision_id: str | None = None,
    blocks: Sequence[str] | None = None,
    source_url: str = "",
) -> DocumentPlan:
    if blocks is not None and len(raw) > 512 * 1024:
        raise ImportErrorResponse("parsed_text_too_large", 413, name)
    if not raw or _CONTROL.search(raw):
        raise ImportErrorResponse("invalid_text", filename=name)
    manifest = ManifestDocument(
        name, git_blob_sha1(raw), len(raw), "upload", "upload", "upload", source_url
    )
    plan = plan_document(
        manifest,
        raw,
        namespace=namespace,
        identity_path=identity,
        original_sha256=original_sha256,
        revision_id=revision_id,
        blocks=blocks,
    )
    if not plan.chunks:
        raise ImportErrorResponse("empty_document", filename=name)
    return plan


def _plan(files: Sequence[ImportedFile]) -> tuple[DocumentPlan, ...]:
    plans = []
    seen: set[str] = set()
    total = 0
    for file in files:
        name = unicodedata.normalize("NFC", file.name)
        key = unicodedata.normalize("NFC", name.casefold())
        if (
            not name
            or name.strip().rstrip(".") != name
            or len(name) > 150
            or _INVALID_NAME.search(name)
            or PurePosixPath(name).suffix.lower() not in {".md", ".txt"}
        ):
            raise ImportErrorResponse("unsupported_file")
        if key in seen:
            raise ImportErrorResponse("duplicate_filename", filename=name)
        seen.add(key)
        raw = _text_bytes(name, file.text)
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise ImportErrorResponse("import_too_large", 413)
        plans.append(_plan_import_bytes(name, raw, namespace="upload", identity=key))
    if sum(len(plan.chunks) for plan in plans) > MAX_NEW_CHUNKS:
        raise ImportErrorResponse("too_many_chunks", 413)
    return tuple(plans)


@dataclass(frozen=True, slots=True)
class ImportDraft:
    version: str
    base_version: str | None
    base_generation: int
    summary: dict[str, Any]

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> ImportDraft:
        return cls(
            row["version"], row["base_version"], row["base_generation"], json.loads(row["summary"])
        )


@dataclass(frozen=True, slots=True)
class PublishedDocument:
    id: str
    name: str
    chunks: int


@dataclass(frozen=True, slots=True)
class ParseCorrection:
    plan: DocumentPlan
    base_sha256: str
    parsed_result: dict[str, Any]


@dataclass(frozen=True, slots=True)
class FeedbackRevision:
    turn_id: UUID
    feedback_at: datetime

    def require_pending(self, db: DatabaseSession, library: str) -> dict[str, Any]:
        row = db.execute(
            """SELECT feedback_at, corrected_at, result FROM quick_answer_turns
            WHERE id=%s AND library_id=%s AND feedback IS NOT NULL FOR UPDATE""",
            (self.turn_id, library),
        ).fetchone()
        if row is None:
            raise ImportErrorResponse("feedback_not_found", 404)
        if row["feedback_at"] != self.feedback_at or row["corrected_at"] is not None:
            raise ImportErrorResponse("stale_feedback", 409)
        return row

    def finish(
        self, db: DatabaseSession, library: str, actor: Principal, action: str, version: str
    ) -> None:
        db.execute(
            """UPDATE quick_answer_turns SET correction_version=%s, correction_action=%s,
            corrected_at=clock_timestamp() WHERE id=%s AND library_id=%s""",
            (version, action, self.turn_id, library),
        )
        AuditEvent(
            "quick_answer.corrected",
            "quick_answer",
            version,
            str(self.turn_id),
            actor.id,
            library_id=library,
        ).write(db)


class LibraryImports:
    def __init__(
        self,
        registry: ReleaseRegistry,
        connections: MilvusConnections,
        locator: str,
        writer: MilvusConnection,
        embedder: EmbeddingClient,
    ):
        if embedder.config.model != EMBEDDING_MODEL:
            raise ValueError("document embedding model does not match the published profile")
        self.registry = registry
        self.connections = connections
        self.locator = locator
        self.writer = writer
        self.embedder = embedder

    def authorize(self, actor: Principal) -> None:
        with self.registry.database.transaction() as db:
            require_session(db, actor, admin=True)

    def libraries(self, actor: Principal, ids: Collection[str]) -> list[dict[str, Any]]:
        with self.registry.database.transaction() as db:
            require_session(db, actor, admin=True)
            return list(
                db.execute(
                    "SELECT id, name FROM libraries WHERE id=ANY(%s) AND (all_users OR "
                    "NOT EXISTS (SELECT 1 FROM web_libraries w WHERE w.library_id=libraries.id) "
                    "OR EXISTS (SELECT 1 FROM library_members m WHERE m.library_id=libraries.id "
                    "AND m.user_id=%s)) ORDER BY name, id",
                    (list(ids), actor.id),
                )
            )

    def record_failure(self, event: AuditEvent) -> None:
        with self.registry.database.transaction() as db:
            event.write(db)

    @staticmethod
    def _draft(
        db: DatabaseSession, actor: Principal, library: str, version: str
    ) -> dict[str, Any] | None:
        return db.execute(
            "SELECT * FROM library_imports WHERE library_id=%s AND actor_id=%s AND version=%s",
            (library, actor.id, version),
        ).fetchone()

    def status(self, actor: Principal, library: str) -> dict[str, Any]:
        with self.registry.database.transaction() as db:
            require_ingestion_access(db, actor, library, allow_isolated=True)
            current = self.registry._state(db, library)
            if library_isolated(db, library):
                return {"current": asdict(current), "documents": [], "drafts": [], "isolated": True}
            drafts = [
                asdict(ImportDraft.from_row(row))
                for row in db.execute(
                    """SELECT * FROM library_imports
                    WHERE library_id=%s AND actor_id=%s AND base_generation=%s
                    ORDER BY created_at DESC LIMIT 10""",
                    (library, actor.id, current.generation),
                )
            ]
            if any("correction" in draft["summary"] for draft in drafts):
                try:
                    require_library(db, actor.id, library)
                except AccessDenied:
                    drafts = [draft for draft in drafts if "correction" not in draft["summary"]]
        documents = []
        if current.version is not None:
            release = self.registry.get(library, current.version)
            state, _ = release.artifacts()
            source = MilvusStore(
                self.connections.resolve(release.uri).config(release.collection, DENSE_WIDTH)
            )
            try:
                documents = [
                    asdict(document) for document in _published_documents(state.documents, source)
                ]
            finally:
                source.close()
        return {"current": asdict(current), "documents": documents, "drafts": drafts}

    def prepare(
        self,
        actor: Principal,
        library: str,
        version: str,
        base_generation: int,
        files: Sequence[ImportedFile],
    ) -> ImportDraft:
        if not _DRAFT.fullmatch(version) or not 1 <= len(files) <= MAX_FILES:
            raise ImportErrorResponse("invalid_import")
        plans = _plan(files)
        request = fingerprint(
            [
                base_generation,
                sorted(
                    (plan.key, plan.document_sha256, plan.metadata_fingerprint) for plan in plans
                ),
            ]
        )
        return self._prepare_change(
            actor, library, version, base_generation, request=request, plans=plans
        )

    def prepare_directory(
        self,
        actor: Principal,
        library: str,
        version: str,
        base_generation: int,
        *,
        plans: tuple[DocumentPlan, ...],
        removing: frozenset[str],
        skipped: tuple[str, ...],
        github_batch: str | None = None,
        feishu_batch: str | None = None,
    ) -> ImportDraft:
        if sum(len(plan.chunks) for plan in plans) > MAX_NEW_CHUNKS:
            raise ImportErrorResponse("too_many_chunks", 413)
        request = fingerprint(
            [
                "directory",
                *([github_batch] if github_batch else []),
                *([feishu_batch] if feishu_batch else []),
                base_generation,
                sorted(removing),
                skipped,
                sorted(
                    (plan.key, plan.document_sha256, plan.metadata_fingerprint) for plan in plans
                ),
            ]
        )
        return self._prepare_change(
            actor,
            library,
            version,
            base_generation,
            request=request,
            plans=plans,
            removing=removing,
            skipped=skipped,
            github_batch=github_batch,
            feishu_batch=feishu_batch,
        )

    def prepare_correction(
        self,
        actor: Principal,
        library: str,
        version: str,
        base_generation: int,
        feedback: FeedbackRevision,
        *,
        citation_id: int,
        citation_ref: tuple[str, str],
        before: str,
        after: str,
        change: ImportedFile | ParseCorrection,
    ) -> ImportDraft:
        parsed = change if isinstance(change, ParseCorrection) else None
        plans = (
            (change.plan,)
            if isinstance(change, ParseCorrection)
            else (
                _plan_import_bytes(
                    change.name,
                    _text_bytes(change.name, change.text),
                    namespace="faq",
                    identity=change.name,
                ),
            )
        )
        if len(plans[0].chunks) > MAX_NEW_CHUNKS:
            raise ImportErrorResponse("too_many_chunks", 413)
        correction = {
            "turn_id": str(feedback.turn_id),
            "feedback_at": feedback.feedback_at.isoformat(),
            "action": "parse" if parsed is not None else "faq",
            "citation_id": citation_id,
            "before": before,
            "after": after,
        }
        return self._prepare_change(
            actor,
            library,
            version,
            base_generation,
            request=fingerprint(
                [base_generation, correction, citation_ref, plans[0].document_sha256]
            ),
            plans=plans,
            correction=correction,
            parsed=parsed,
            faq_reference=citation_ref if parsed is None else None,
        )

    def prepare_removal(
        self,
        actor: Principal,
        library: str,
        version: str,
        base_generation: int,
        document_ids: Sequence[str],
    ) -> ImportDraft:
        removing = frozenset(document_ids)
        if not _DRAFT.fullmatch(version) or not removing or len(removing) != len(document_ids):
            raise ImportErrorResponse("invalid_removal")
        request = fingerprint(["remove", base_generation, sorted(removing)])
        return self._prepare_change(
            actor, library, version, base_generation, request=request, removing=removing
        )

    def _prepare_change(
        self,
        actor: Principal,
        library: str,
        version: str,
        base_generation: int,
        *,
        request: str,
        plans: tuple[DocumentPlan, ...] = (),
        removing: frozenset[str] = frozenset(),
        skipped: tuple[str, ...] = (),
        github_batch: str | None = None,
        feishu_batch: str | None = None,
        correction: dict[str, Any] | None = None,
        parsed: ParseCorrection | None = None,
        faq_reference: tuple[str, str] | None = None,
    ) -> ImportDraft:
        # Do not hold account locks while documents are sent to the embedder.
        with self.registry.database.transaction() as lock:
            result = lock.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0)) AS acquired",
                (f"zhrag import: {self.registry.database.schema}:{library}",),
            ).fetchone()
            assert result is not None
            if not result["acquired"]:
                raise ImportErrorResponse("import_busy", 409)
            feedback = _draft_feedback(correction) if correction is not None else None
            with self.registry.database.transaction() as db:
                require_ingestion_access(db, actor, library)
                if feedback is not None:
                    require_library(db, actor.id, library)
                row = db.execute(
                    "SELECT * FROM library_imports WHERE library_id=%s AND version=%s",
                    (library, version),
                ).fetchone()
                if row is not None:
                    if row["actor_id"] != actor.id or row["request_fingerprint"] != request:
                        raise ImportErrorResponse("idempotency_conflict", 409)
                    return ImportDraft.from_row(row)
                base = self.registry._state(db, library)
                if base.generation != base_generation:
                    raise ImportErrorResponse("stale_library_release", 409)
                if feedback is not None:
                    feedback.require_pending(db, library)
            previous = self.registry.get(library, base.version) if base.version else None

            def guard() -> None:
                with self.registry.database.transaction() as db:
                    require_ingestion_access(db, actor, library)
                    if feedback is not None:
                        require_library(db, actor.id, library)

            release, summary = self._build(
                previous,
                plans,
                removing=removing,
                guard=guard,
                parsed=parsed,
                faq_reference=faq_reference,
            )
            if correction is not None:
                summary["correction"] = correction
            if skipped:
                summary["skipped"] = list(skipped)
            draft = ImportDraft(version, base.version, base.generation, summary)
            with self.registry.database.transaction() as db:
                require_ingestion_access(db, actor, library, lock=True)
                if self.registry._state(db, library, lock=True) != base:
                    raise ImportErrorResponse("stale_library_release", 409)
                if feedback is not None:
                    require_library(db, actor.id, library)
                    feedback.require_pending(db, library)
                if parsed is not None:
                    plan = parsed.plan
                    db.execute(
                        """INSERT INTO library_parse_corrections VALUES (%s,%s,%s,%s,%s)
                        ON CONFLICT DO NOTHING""",
                        (
                            library,
                            plan.key,
                            plan.document_sha256,
                            plan.metadata_fingerprint,
                            Jsonb(parsed.parsed_result),
                        ),
                    )
                if self.registry._prepare(db, library, version, release):
                    AuditEvent(
                        "library.prepare",
                        "library_release",
                        version,
                        version,
                        actor.id,
                        library_id=library,
                    ).write(db)
                self._record_remote_source(
                    db, library, version, base.version, kind="github", batch=github_batch
                )
                self._record_remote_source(
                    db, library, version, base.version, kind="feishu", batch=feishu_batch
                )
                db.execute(
                    """INSERT INTO library_imports
                    (library_id, version, actor_id, base_version, base_generation,
                     request_fingerprint, summary) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        library,
                        version,
                        actor.id,
                        base.version,
                        base.generation,
                        request,
                        json_text(summary),
                    ),
                )
            return draft

    @staticmethod
    def _record_remote_source(
        db: DatabaseSession,
        library: str,
        version: str,
        base: str | None,
        *,
        kind: Literal["github", "feishu"],
        batch: str | None,
    ) -> None:
        table = sql.Identifier(f"{kind}_release_sources")
        db.execute(
            sql.SQL("""
                INSERT INTO {} (library_id,version,source_id,batch_id)
                SELECT library_id,%s,source_id,batch_id FROM {} WHERE library_id=%s AND version=%s
            """).format(table, table),
            (version, library, base),
        )
        if batch:
            cursor = db.execute(
                sql.SQL("""
                    INSERT INTO {} (library_id,version,source_id,batch_id)
                    SELECT library_id,%s,source_id,last_batch FROM remote_ingestion_sources
                    WHERE library_id=%s AND last_batch=%s AND kind=%s
                    ON CONFLICT (library_id,version,source_id)
                    DO UPDATE SET batch_id=excluded.batch_id
                """).format(table),
                (version, library, batch, kind),
            )
            if not cursor.rowcount:
                raise ImportErrorResponse(f"{kind}_stale_batch", 409)

    def publish(self, actor: Principal, library: str, version: str) -> ReleaseState:
        with self.registry.database.transaction() as db:
            require_ingestion_access(db, actor, library)
            row = self._draft(db, actor, library, version)
        if row is None:
            raise ImportErrorResponse("draft_not_found", 404)
        draft = ImportDraft.from_row(row)
        correction = draft.summary.get("correction")

        def finish_correction(db: DatabaseSession, target: str) -> None:
            assert correction is not None
            feedback = _draft_feedback(correction)
            feedback.require_pending(db, library)
            feedback.finish(db, library, actor, correction["action"], target)

        expected = ReleaseState(draft.base_version, None, draft.base_generation)
        initial = self.registry.get(library, version) if draft.base_version is None else None
        try:
            return self.registry.switch(
                actor,
                library,
                "register" if initial else "activate",
                f"{version}-publish",
                expected,
                version=version,
                initial=initial,
                require_membership=correction is not None,
                on_switch=finish_correction if correction is not None else None,
            )
        except ValueError as exc:
            if str(exc) in {"stale_library_release", "idempotency_conflict"}:
                raise ImportErrorResponse(str(exc), 409) from None
            raise

    def rollback(
        self, actor: Principal, library: str, expected: ReleaseState, request_id: str
    ) -> ReleaseState:
        try:
            return self.registry.switch(
                actor, library, "rollback", request_id, expected, version=expected.previous_version
            )
        except ValueError as exc:
            if str(exc) in {"stale_library_release", "idempotency_conflict"}:
                raise ImportErrorResponse(str(exc), 409) from None
            raise

    def _build(
        self,
        previous: Release | None,
        plans: tuple[DocumentPlan, ...],
        *,
        removing: frozenset[str],
        guard: Callable[[], None],
        parsed: ParseCorrection | None = None,
        faq_reference: tuple[str, str] | None = None,
    ) -> tuple[Release, dict[str, Any]]:
        with ExitStack() as stack:
            documents: dict[str, Mapping[str, object]] = {}
            scope = PERSONAL_LIBRARY_SCOPE
            params = BM25Params()
            chunker = chunker_fingerprint(target_tokens=400, hard_max_tokens=600)
            source = None
            if previous is not None:
                state, index = previous.artifacts()
                documents.update(state.documents)
                scope = state.scope
                params = index.params
                if removing and not plans:
                    chunker = state.chunker_fingerprint
                connection = self.connections.resolve(previous.uri)
                source = stack.enter_context(
                    MilvusStore(connection.config(previous.collection, DENSE_WIDTH))
                )
                verify_physical_count(source, state)
            files, changed = _apply_changes(
                documents, source, plans, removing, parsed=parsed, faq_reference=faq_reference
            )
            old_passages = _read_retained(source, documents) if source is not None else []
            corpus = {passage.doc_id: passage.text for passage in old_passages}
            inputs = {
                chunk.chunk_id: chunk.contextual_text
                for plan, _ in changed
                for chunk in plan.chunks
            }
            corpus.update(inputs)
            sparse = build_sparse_index(corpus, params=params, allow_empty=bool(removing))
            vectors = {}
            if inputs:
                guard()
                try:
                    with access_control(guard):
                        vectors = dict(
                            zip(inputs, self.embedder.embed_all(list(inputs.values())), strict=True)
                        )
                except SystemExit:
                    raise ImportErrorResponse("embedding_failed", 502) from None
            collection = f"zhrag_import_{uuid.uuid4().hex}"
            target = stack.enter_context(MilvusStore(self.writer.config(collection, DENSE_WIDTH)))
            if target.collection_exists():
                raise ValueError("physical collection already exists")
            target.ensure_collection()
            if source is not None:
                _copy_retained(source, target, old_passages, sparse)
            for plan, entry in changed:
                documents[plan.key] = entry
                target.upsert(
                    [
                        ChunkRecord(
                            chunk.chunk_id,
                            chunk.contextual_text,
                            tuple(vectors[chunk.chunk_id]),
                            sparse.vector_for(chunk.chunk_id),
                            plan.key,
                            plan.document_sha256,
                            chunk.ordinal,
                            {
                                **plan.metadata,
                                "title": plan.path,
                                "heading_path": " > ".join(chunk.heading_path),
                                "approx_tokens": chunk.approx_tokens,
                            },
                        )
                        for chunk in plan.chunks
                    ]
                )
            if "://" in target.config.uri:
                target.flush()
            state = IngestState(
                scope,
                chunker,
                DOCUMENT_EMBEDDING_PROFILE,
                sparse.index.fingerprint,
                collection,
                documents,
            )
            verify_publication(target, state, sparse.index)
            release = Release(
                self.locator,
                collection,
                investigation_snapshot(state),
                json_text(state_payload(state)),
                json_text(sparse_index_payload(sparse.index)),
            )
            return release, {"files": files, "documents": len(documents), "chunks": len(corpus)}


def _draft_feedback(correction: Mapping[str, Any]) -> FeedbackRevision:
    return FeedbackRevision(
        UUID(correction["turn_id"]), datetime.fromisoformat(correction["feedback_at"])
    )


def change_action(former: Mapping[str, object] | None, candidate: Mapping[str, object]) -> str:
    if former is None:
        return "added"
    former_sha = former.get("document_sha256")
    accepted = {former_sha}
    if "parsed_base_sha256" in former and "parsed_base_sha256" not in candidate:
        accepted.add(former["parsed_base_sha256"])
    if (
        candidate["document_sha256"] in accepted
        and former.get("metadata_fingerprint") == candidate["metadata_fingerprint"]
    ):
        return "unchanged"
    return "updated"


def _apply_changes(
    documents: dict[str, Mapping[str, object]],
    source: MilvusStore | None,
    plans: tuple[DocumentPlan, ...],
    removing: frozenset[str],
    *,
    parsed: ParseCorrection | None = None,
    faq_reference: tuple[str, str] | None = None,
) -> tuple[list[dict[str, str | int]], list[tuple[DocumentPlan, Mapping[str, object]]]]:
    files: list[dict[str, str | int]] = []
    if removing:
        if source is None or not removing.issubset(documents):
            raise ImportErrorResponse("document_not_found", 404)
        removed = {key: documents.pop(key) for key in removing}
        files.extend(
            {"name": document.name, "action": "removed", "chunks": document.chunks}
            for document in _published_documents(removed, source)
        )
    changed: list[tuple[DocumentPlan, Mapping[str, object]]] = []
    for plan in plans:
        action, entry = _document_change(documents.get(plan.key), plan, parsed, faq_reference)
        files.append({"name": plan.path, "action": action, "chunks": len(plan.chunks)})
        if action != "unchanged":
            documents.pop(plan.key, None)
            changed.append((plan, entry))
    if not changed and not removing:
        raise ImportErrorResponse("nothing_changed", 409)
    if source is not None:
        updated = {plan.key: entry for plan, entry in changed}
        for document in _published_documents(_expired_faqs(documents, updated), source):
            documents.pop(document.id)
            files.append({"name": document.name, "action": "removed", "chunks": document.chunks})
    return files, changed


def _document_change(
    former: Mapping[str, object] | None,
    plan: DocumentPlan,
    parsed: ParseCorrection | None,
    faq_reference: tuple[str, str] | None,
) -> tuple[str, dict[str, object]]:
    row: dict[str, object] = {
        "document_sha256": plan.document_sha256,
        "metadata_fingerprint": plan.metadata_fingerprint,
        "chunk_ids": list(plan.chunk_ids),
    }
    entry = {**row, "name": plan.path}
    if faq_reference is not None:
        entry["faq_citation"] = list(faq_reference)
    if original := plan.metadata.get("original_sha256"):
        entry["original_sha256"] = original
        if revision := plan.metadata.get("revision_id"):
            entry["revision_id"] = revision
        if parsed is not None:
            entry["parsed_base_sha256"] = parsed.base_sha256
        return change_action(former, entry), entry
    if former is None:
        return "added", entry
    return ("unchanged" if former in (row, entry) else "updated"), entry


def _expired_faqs(
    documents: Mapping[str, Mapping[str, object]], updates: Mapping[str, Mapping[str, object]]
) -> dict[str, Mapping[str, object]]:
    expired = {}
    for key, entry in documents.items():
        ref = entry.get("faq_citation")
        if not isinstance(ref, list):
            continue
        evidence = updates.get(ref[0]) or documents.get(ref[0], {})
        ids = evidence.get("chunk_ids")
        if not isinstance(ids, list) or ref[1] not in ids:
            expired[key] = entry
    return expired


def _published_documents(
    documents: Mapping[str, Mapping[str, object]], source: MilvusStore
) -> list[PublishedDocument]:
    result = []
    legacy: dict[str, PublishedDocument] = {}
    for key, row in documents.items():
        ids = row.get("chunk_ids")
        if not isinstance(ids, list) or not ids:
            raise ValueError("active release has an invalid chunk manifest")
        name = row.get("name")
        display = PublishedDocument(key, str(name or key.partition(":")[2] or key), len(ids))
        if not name and key.startswith("upload:"):
            legacy[ids[0]] = display
        else:
            result.append(display)
    for batch in batched(legacy, 128, strict=False):
        passages = source.fetch(batch)
        if tuple(passage.doc_id for passage in passages) != batch:
            raise ValueError("active release has missing passages")
        for passage in passages:
            former = legacy[passage.doc_id]
            title = passage.metadata.get("title")
            name = title if isinstance(title, str) and title else former.name
            result.append(PublishedDocument(former.id, name, former.chunks))
    return sorted(result, key=lambda item: (item.name.casefold(), item.id))


def _read_retained(
    store: MilvusStore, documents: Mapping[str, Mapping[str, object]]
) -> list[Passage]:
    ids: list[str] = []
    for document in documents.values():
        chunk_ids = document.get("chunk_ids")
        if not isinstance(chunk_ids, list):
            raise ValueError("active release has an invalid chunk manifest")
        ids.extend(str(chunk_id) for chunk_id in chunk_ids)
    passages: list[Passage] = []
    for batch in batched(sorted(ids), 128, strict=False):
        fetched = store.fetch(batch)
        if tuple(passage.doc_id for passage in fetched) != batch:
            raise ValueError("active release has missing passages")
        passages.extend(fetched)
    return passages


def _copy_retained(
    source: MilvusStore, target: MilvusStore, passages: list[Passage], sparse: SparseBuild
) -> None:
    for batch in batched(passages, 128, strict=False):
        dense = source.fetch_dense_vectors([passage.doc_id for passage in batch])
        target.upsert(
            [
                ChunkRecord(
                    passage.doc_id,
                    passage.text,
                    dense[passage.doc_id],
                    sparse.vector_for(passage.doc_id),
                    passage.source_key,
                    passage.document_sha256,
                    passage.ordinal,
                    passage.metadata,
                )
                for passage in batch
            ]
        )
