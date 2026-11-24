"""Validate a document manifest, its vocabulary and a physical Milvus collection."""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path

from zhrag.ingest import IngestState, parse_state, read_state
from zhrag.investigation_store import fingerprint
from zhrag.lexical import SparseIndex, build_sparse_index, read_sparse_index
from zhrag.lexical.sparse import parse_sparse_index
from zhrag.store import MilvusStore

DENSE_WIDTH = 4096
EMBEDDING_MODEL = "Qwen/Qwen3-Embedding-8B"
DOCUMENT_EMBEDDING_PROFILE = "qwen3-embedding-8b-tidb-doc-4096-v1"


def validate_artifacts(state: IngestState, index: SparseIndex) -> None:
    if index.fingerprint != state.sparse_fingerprint:
        raise ValueError("sparse vocabulary does not match the published state")
    if state.embedding_profile != DOCUMENT_EMBEDDING_PROFILE:
        raise ValueError("published document embedding profile is incompatible with this service")
    if not state.collection_name:
        raise ValueError("published state has no physical collection name")
    if len(state.chunk_ids()) != index.document_count:
        raise ValueError("published state and sparse index disagree on chunk count")


def load_artifacts(directory: Path) -> tuple[IngestState, SparseIndex]:
    if not all((directory / name).is_file() for name in ("state.json", "sparse_index.json")):
        raise ValueError("published index artifacts are missing")
    state = read_state(directory / "state.json")
    if state is None:
        raise ValueError("the published state is absent")
    index = read_sparse_index(directory / "sparse_index.json")
    validate_artifacts(state, index)
    return state, index


def parse_artifacts(manifest: object, vocabulary: object) -> tuple[IngestState, SparseIndex]:
    state = parse_state(manifest)
    index = parse_sparse_index(vocabulary)
    validate_artifacts(state, index)
    return state, index


def investigation_snapshot(state: IngestState) -> str:
    """Keep the original snapshot contract so existing investigations can resolve it."""
    return fingerprint(
        {
            "contract": "investigation-index-snapshot-v1",
            "collection": state.collection_name,
            "scope": state.scope,
            "chunker": state.chunker_fingerprint,
            "embedding": state.embedding_profile,
            "sparse": state.sparse_fingerprint,
            "documents": {key: dict(value) for key, value in state.documents.items()},
        }
    )


def verify_physical_count(store: MilvusStore, state: IngestState) -> int:
    if store.collection_name != state.collection_name or store.dense_dimensions != DENSE_WIDTH:
        raise ValueError("Milvus collection or dense width does not match the published state")
    store.load_existing_collection()
    count = store.count()
    if count != len(state.chunk_ids()):
        raise ValueError("Milvus row count does not match the published state")
    return count


def _manifest_rows(state: IngestState) -> dict[str, tuple[str, object, int]]:
    rows = {}
    for source, record in state.documents.items():
        ids = record.get("chunk_ids")
        if not source or not isinstance(ids, list) or not ids:
            raise ValueError("each document requires an ordered list of chunk IDs")
        for ordinal, chunk_id in enumerate(ids):
            if not isinstance(chunk_id, str) or not chunk_id or chunk_id in rows:
                raise ValueError("manifest chunk IDs must be non-empty and unique")
            rows[chunk_id] = (source, record["document_sha256"], ordinal)
    return rows


def verify_publication(store: MilvusStore, state: IngestState, index: SparseIndex) -> None:
    """Certify every row and its stored BM25 vector against the build artifacts."""
    verify_physical_count(store, state)
    expected = _manifest_rows(state)
    ids = sorted(expected)
    corpus = {}
    for offset in range(0, len(ids), 128):
        batch = ids[offset : offset + 128]
        passages = store.fetch(batch)
        if [passage.doc_id for passage in passages] != batch:
            raise ValueError("Milvus chunk IDs do not match the document manifest")
        vectors = store.fetch_sparse_vectors(batch)
        for passage in passages:
            chunk_id = passage.doc_id
            actual = (passage.source_key, passage.document_sha256, passage.ordinal)
            if actual != expected[chunk_id]:
                raise ValueError(
                    "Milvus source, document hash or ordinal differs from the manifest"
                )
            weights = dict(index.encode_document(passage.text))
            stored = vectors.get(chunk_id, {})
            if not _same_weights(weights, stored):
                raise ValueError("Milvus sparse vectors do not match the published vocabulary")
            corpus[chunk_id] = passage.text
    if build_sparse_index(corpus, params=index.params, allow_empty=True).index != index:
        raise ValueError(
            "Milvus passage fingerprint or vocabulary differs from the build artifacts"
        )


def _same_weights(expected: Mapping[int, float], actual: Mapping[int, float]) -> bool:
    return expected.keys() == actual.keys() and all(
        math.isclose(value, actual[key], rel_tol=1e-6) for key, value in expected.items()
    )
