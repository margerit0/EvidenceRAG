"""Build a versioned TiDB index into a shadow collection, then switch the alias.

    uv run python scripts/build_index.py --dry-run
    uv run python scripts/build_index.py --embed --publish

The build is deliberately staged so that an interrupted or failed run can never
leave a half-written collection serving traffic:

1. plan  -- read the manifest, verify bytes, chunk, and compute stable ids.
2. embed -- reuse cached dense vectors by chunk id and embed only what is new.
             This is the only paid step, and it requires ``--embed``.
3. write -- upsert every desired row into a *new* versioned collection.
4. check -- verify the row count and a sample round trip in that collection.
5. switch -- point the alias at it and only then persist the success state.

Sparse vectors are rebuilt for the whole collection on every build, because BM25
statistics are corpus-global: one added chunk changes IDF and average length for
every other row. Reusing them per-document would silently mix two vocabularies.

Nothing written here belongs in Git: chunks, vectors, vocabulary, state, and the
Milvus database all land under gitignored paths.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

from zhrag.ingest import (
    DocumentPlan,
    IngestState,
    Scope,
    chunker_fingerprint,
    diff_documents,
    document_loader,
    load_manifest,
    plan_documents,
    read_state,
    reusable_chunk_ids,
    scope_fingerprint,
    write_state,
)
from zhrag.io_utils import exclusive_lock, replace_files
from zhrag.lexical import build_sparse_index, write_sparse_index
from zhrag.lexical.sparse import SparseBuild
from zhrag.milvus_connections import MilvusConnections
from zhrag.providers.embedding import EmbeddingClient, EmbeddingConfig, load_env, load_or_embed
from zhrag.store import ChunkRecord, MilvusStore

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "tidb-rag-curated" / "selected_manifest.json"
DOCUMENTS = ROOT / "tidb-rag-curated" / "documents"
ARTIFACTS = ROOT / "indexes" / "tidb"
TARGET_TOKENS = 400
HARD_MAX_TOKENS = 600
#: Named separately from the frozen news benchmark profile. The instruction and
#: the corpus both differ, so rerank/retrieval numbers measured on CRUD-RAG do
#: not transfer to this index and must not be reported as if they did.
EMBEDDING_PROFILE = "qwen3-embedding-8b-tidb-doc-4096-v1"
DENSE_WIDTH = 4096
ARTIFACT_LOCK = ".artifacts.lock"


def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--documents", type=Path, default=DOCUMENTS)
    parser.add_argument("--artifacts", type=Path, default=ARTIFACTS)
    parser.add_argument("--uri", default=str(ARTIFACTS / "milvus.db"))
    parser.add_argument("--alias", default="tidb_chunks")
    parser.add_argument("--version", default="v1", help="shadow collection suffix")
    parser.add_argument(
        "--include-releases",
        action="store_true",
        help="also index temporal_releases (excluded by default: release notes date)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="plan and report only; no network, no database, no state write",
    )
    parser.add_argument(
        "--embed",
        action="store_true",
        help="allow paid embedding requests for chunks missing from the cache",
    )
    publication = parser.add_mutually_exclusive_group()
    publication.add_argument(
        "--publish",
        action="store_true",
        help="switch the alias and persist the state after verification",
    )
    publication.add_argument(
        "--stage",
        action="store_true",
        help="write a new physical collection and its artifacts for PostgreSQL publication",
    )
    return parser.parse_args(argv)


def _scope(include_releases: bool) -> Scope:
    return Scope(exclude_collections=frozenset()) if include_releases else Scope.evergreen()


def _report_plan(planned: tuple[DocumentPlan, ...], delta_counts: dict[str, int]) -> None:
    chunks = sum(len(plan.chunks) for plan in planned)
    tokens = [chunk.approx_tokens for plan in planned for chunk in plan.chunks]
    tokens.sort()
    print(f"documents: {len(planned):,}   chunks: {chunks:,}")
    if tokens:
        p50 = tokens[len(tokens) // 2]
        p90 = tokens[min(len(tokens) - 1, int(len(tokens) * 0.9))]
        print(f"tokens/chunk: p50={p50:,}  p90={p90:,}  max={tokens[-1]:,}")
    print("delta: " + "  ".join(f"{name}={count:,}" for name, count in delta_counts.items()))


def _records(
    planned: tuple[DocumentPlan, ...],
    vectors: dict[str, list[float]],
    sparse: SparseBuild,
) -> list[ChunkRecord]:
    return [
        ChunkRecord(
            doc_id=chunk.chunk_id,
            text=chunk.contextual_text,
            dense=tuple(vectors[chunk.chunk_id]),
            sparse=sparse.vector_for(chunk.chunk_id),
            source_key=plan.key,
            document_sha256=plan.document_sha256,
            ordinal=chunk.ordinal,
            metadata={
                **dict(plan.metadata),
                "heading_path": " > ".join(chunk.heading_path),
                "approx_tokens": chunk.approx_tokens,
            },
        )
        for plan in planned
        for chunk in plan.chunks
    ]


def _write_and_verify(
    store: MilvusStore,
    records: list[ChunkRecord],
    *,
    collection_name: str,
) -> None:
    """Fill the shadow collection and prove it is complete before publication."""
    store.ensure_collection()
    written = 0
    for start in range(0, len(records), 128):
        written += store.upsert(records[start : start + 128])
    print(f"wrote {written:,} rows into {collection_name}")

    if "://" in store.config.uri:
        store.flush()
    rows = store.count()
    if rows != len(records):
        raise SystemExit(f"! {collection_name} holds {rows:,} rows, expected {len(records):,}")
    sample = [record.doc_id for record in records[:5]]
    if [passage.doc_id for passage in store.fetch(sample)] != sample:
        raise SystemExit("! sample round trip did not return the requested rows")


def _publish(
    store: MilvusStore,
    args: argparse.Namespace,
    *,
    planned: tuple[DocumentPlan, ...],
    sparse: SparseBuild,
    scope: Scope,
    collection_name: str,
) -> None:
    """Write the bundle, switching the alias only for the local index workflow."""
    sparse_target = args.artifacts / "sparse_index.json"
    state_target = args.artifacts / "state.json"
    staged_sparse = sparse_target.with_suffix(sparse_target.suffix + ".tmp")
    staged_state = state_target.with_suffix(state_target.suffix + ".tmp")
    staged = (staged_sparse, staged_state)
    state = IngestState(
        scope=scope_fingerprint(scope),
        chunker_fingerprint=chunker_fingerprint(
            target_tokens=TARGET_TOKENS,
            hard_max_tokens=HARD_MAX_TOKENS,
        ),
        embedding_profile=EMBEDDING_PROFILE,
        sparse_fingerprint=sparse.index.fingerprint,
        collection_name=collection_name,
        documents={
            plan.key: {
                "document_sha256": plan.document_sha256,
                "metadata_fingerprint": plan.metadata_fingerprint,
                "chunk_ids": list(plan.chunk_ids),
            }
            for plan in planned
        },
    )
    try:
        write_sparse_index(staged_sparse, sparse.index)
        write_state(staged_state, state)
        # The operation lock prevents two index builds from sharing these staged
        # names. Acquire the cross-artifact lock before touching the live alias so
        # a contending documentation/evaluation reader leaves the old index live.
        with exclusive_lock(args.artifacts / "eval" / ARTIFACT_LOCK):
            if not getattr(args, "stage", False):
                store.activate_alias(args.alias)
            replace_files(
                (
                    (staged_sparse, sparse_target),
                    (staged_state, state_target),
                )
            )
    finally:
        for path in staged:
            path.unlink(missing_ok=True)
    if getattr(args, "stage", False):
        print(f"staged {collection_name} for PostgreSQL publication")
    else:
        print(f"published {args.alias} -> {collection_name}")


def _build(
    args: argparse.Namespace,
    planned: tuple[DocumentPlan, ...],
    corpus: dict[str, str],
    *,
    sparse: SparseBuild,
    scope: Scope,
    collection_name: str,
) -> int:
    connection = MilvusConnections.from_env().resolve(args.uri)
    store = MilvusStore(connection.config(collection_name, DENSE_WIDTH))
    try:
        if args.stage and (store.collection_exists() or (args.artifacts / "state.json").exists()):
            raise ValueError("--stage requires a new physical collection and artifact directory")
        env = load_env(ROOT / ".env")
        client = EmbeddingClient(EmbeddingConfig.from_env(env))
        if args.stage and client.config.model != "Qwen/Qwen3-Embedding-8B":
            raise ValueError("configured embedding model is incompatible with the staged profile")
        vectors = load_or_embed(
            args.artifacts / "dense_cache.jsonl",
            corpus,
            client,
            model=client.config.model,
            log=print,
        )
        records = _records(planned, vectors, sparse)
        _write_and_verify(store, records, collection_name=collection_name)
        if not (args.publish or args.stage):
            print(f"built {collection_name}; re-run with --publish to switch {args.alias!r}")
            return 0
        _publish(
            store,
            args,
            planned=planned,
            sparse=sparse,
            scope=scope,
            collection_name=collection_name,
        )
    finally:
        store.close()

    return 0


def main(argv: list[str] | None = None) -> int:
    _reconfigure_streams()
    args = _parse_args(argv)

    for path, label in ((args.manifest, "manifest"), (args.documents, "documents")):
        if not path.exists():
            print(f"! {path} ({label}) not found -- run tidb-rag-curated/download_curated.ps1")
            return 1

    scope = _scope(args.include_releases)
    manifest = load_manifest(args.manifest)
    planned = plan_documents(
        manifest,
        scope=scope,
        load=document_loader(args.documents),
        target_tokens=TARGET_TOKENS,
        hard_max_tokens=HARD_MAX_TOKENS,
    )
    previous = read_state(args.artifacts / "state.json")
    delta = diff_documents(planned, previous, scope=scope, manifest=manifest)
    _report_plan(planned, dict(delta.counts))

    corpus = {chunk.chunk_id: chunk.contextual_text for plan in planned for chunk in plan.chunks}
    total = sum(len(plan.chunks) for plan in planned)
    if not corpus:
        print("! the selected scope produced no chunks")
        return 1
    if len(corpus) != total:
        print(f"! {total - len(corpus):,} chunk ids collide across the planned corpus")
        return 1

    sparse = build_sparse_index(corpus)
    print(
        f"sparse vocabulary: {len(sparse.index.terms):,} bigrams ({sparse.index.fingerprint[:12]})"
    )
    reusable = reusable_chunk_ids(planned, previous, embedding_profile=EMBEDDING_PROFILE)
    print(f"dense vectors reusable by chunk id: {len(reusable):,} of {len(corpus):,}")

    collection_name = f"tidb_chunks_{args.version}"
    if args.stage:
        collection_name += f"_{uuid.uuid4().hex}"
    if args.dry_run:
        print(f"dry run: would build {collection_name} and leave the alias untouched")
        return 0
    if not args.embed:
        print("! refusing to embed without --embed (this step sends paid requests)")
        return 1
    with exclusive_lock(args.artifacts / ".index.lock"):
        return _build(
            args,
            planned,
            corpus,
            sparse=sparse,
            scope=scope,
            collection_name=collection_name,
        )


if __name__ == "__main__":
    raise SystemExit(main())
