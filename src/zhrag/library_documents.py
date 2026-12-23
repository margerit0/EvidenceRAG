"""Read immutable library documents and compare a proposed rollback."""

from __future__ import annotations

from dataclasses import asdict
from itertools import batched
from typing import Any

from zhrag.identity import Principal, require_ingestion_access, require_library_available
from zhrag.index_publication import DENSE_WIDTH
from zhrag.library_imports import ImportErrorResponse, _published_documents
from zhrag.library_releases import Release, ReleaseRegistry, ReleaseState
from zhrag.milvus_connections import MilvusConnections
from zhrag.store import MilvusStore, Passage


class LibraryDocuments:
    def __init__(self, registry: ReleaseRegistry, connections: MilvusConnections):
        self.registry = registry
        self.connections = connections

    def _authorize(self, actor: Principal, library: str) -> ReleaseState:
        with self.registry.database.transaction() as db:
            require_ingestion_access(db, actor, library)
            require_library_available(db, library)
            return self.registry._state(db, library)

    def _release(self, library: str, version: str) -> Release:
        release = self.registry.find(library, version)
        if release is None:
            raise ImportErrorResponse("library_version_not_found", 404)
        return release

    def _store(self, release: Release) -> MilvusStore:
        return MilvusStore(
            self.connections.resolve(release.uri).config(release.collection, DENSE_WIDTH)
        )

    def content(
        self, actor: Principal, library: str, version: str, document_id: str
    ) -> dict[str, Any]:
        self._authorize(actor, library)
        release = self._release(library, version)
        entry = release.artifacts()[0].documents.get(document_id)
        if entry is None:
            raise ImportErrorResponse("document_not_found", 404)
        ids = entry.get("chunk_ids")
        if not isinstance(ids, list) or not ids or len(set(ids)) != len(ids):
            raise ImportErrorResponse("document_content_unavailable", 503)
        passages: list[Passage] = []
        with self._store(release) as source:
            for batch in batched(ids, 128, strict=False):
                fetched = source.fetch(batch)
                if tuple(passage.doc_id for passage in fetched) != batch:
                    raise ImportErrorResponse("document_content_unavailable", 503)
                passages.extend(fetched)
        passages.sort(key=lambda passage: passage.ordinal)
        if any(
            passage.source_key != document_id
            or passage.document_sha256 != entry.get("document_sha256")
            or passage.ordinal != ordinal
            for ordinal, passage in enumerate(passages)
        ):
            raise ImportErrorResponse("document_content_unavailable", 503)
        name = entry.get("name") or passages[0].metadata.get("title")
        self._authorize(actor, library)
        return {
            "id": document_id,
            "name": str(name or document_id.partition(":")[2] or document_id),
            "version": version,
            "chunks": [
                {
                    "id": passage.doc_id,
                    "ordinal": passage.ordinal,
                    "text": passage.text,
                    "heading": str(passage.metadata.get("heading_path") or ""),
                }
                for passage in passages
            ],
        }

    def rollback_preview(
        self, actor: Principal, library: str, expected: ReleaseState
    ) -> dict[str, Any]:
        current = self._authorize(actor, library)
        if current != expected:
            raise ImportErrorResponse("stale_library_release", 409)
        if current.version is None or current.previous_version is None:
            raise ImportErrorResponse("rollback_unavailable", 409)
        before = self._release(library, current.version)
        after = self._release(library, current.previous_version)
        before_entries = before.artifacts()[0].documents
        after_entries = after.artifacts()[0].documents
        try:
            with self._store(before) as source:
                before_documents = {
                    item.id: item for item in _published_documents(before_entries, source)
                }
            with self._store(after) as source:
                after_documents = {
                    item.id: item for item in _published_documents(after_entries, source)
                }
        except ValueError:
            raise ImportErrorResponse("document_content_unavailable", 503) from None
        files: list[dict[str, Any]] = []
        for key in before_entries.keys() | after_entries.keys():
            old, new = before_entries.get(key), after_entries.get(key)
            action = (
                "added"
                if old is None
                else "removed"
                if new is None
                else "unchanged"
                if old == new
                else "updated"
            )
            files.append(
                {
                    "id": key,
                    "name": (after_documents.get(key) or before_documents[key]).name,
                    "action": action,
                    "before_chunks": before_documents[key].chunks if old else 0,
                    "after_chunks": after_documents[key].chunks if new else 0,
                }
            )
        if self._authorize(actor, library) != current:
            raise ImportErrorResponse("stale_library_release", 409)
        return {
            "current": asdict(current),
            "files": sorted(files, key=lambda item: (item["name"].casefold(), item["id"])),
        }
