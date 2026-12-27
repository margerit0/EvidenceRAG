"""Serve the published TiDB index through the optional FastAPI layer.

    uv run --extra service --extra milvus python scripts/serve.py --local
    uv run --extra service --extra milvus python scripts/serve.py --local --no-rerank
    uv run --extra service --extra milvus python scripts/serve.py --local \
        --no-rerank --query-cache indexes/tidb/eval/query_embeddings_4096.jsonl

This is the composition root. Importing it does not read ``.env``, open Milvus,
or make a provider request; those side effects happen only in :func:`main` after
all local artifacts and profile contracts have been validated.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Protocol

from psycopg import Error as DatabaseError

from zhrag.agent import AgentSettings, DocumentAgent
from zhrag.answering import Answerer, AnswerSettings
from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.embedding_contract import validate_embedding_cache
from zhrag.identity import IdentityStore
from zhrag.index_publication import (
    DENSE_WIDTH,
    DOCUMENT_EMBEDDING_PROFILE,  # noqa: F401 - fixture contract
    EMBEDDING_MODEL,
    verify_publication,
)
from zhrag.index_publication import investigation_snapshot as _investigation_snapshot
from zhrag.index_publication import load_artifacts as _load_published_artifacts
from zhrag.ingest import IngestState
from zhrag.investigation_store import fingerprint
from zhrag.io_utils import read_json, read_jsonl
from zhrag.lexical import SparseIndex
from zhrag.library_catalog import LibraryCatalog
from zhrag.library_imports import PERSONAL_LIBRARY_SCOPE, LibraryImports
from zhrag.library_releases import ReleaseRegistry
from zhrag.milvus_connections import MilvusConnections, normalize_milvus_locator
from zhrag.postgres import Postgres
from zhrag.retrieval.online import OnlineRetriever, OnlineSettings, PassageReranker
from zhrag.service.access import LibraryRuntime, SharedService
from zhrag.service.app import ServiceInfo, create_app
from zhrag.service.observability import profile_fingerprint
from zhrag.store import MilvusConfig, MilvusStore

if TYPE_CHECKING:
    from zhrag.investigation_executor import GenerationProviders, RetrievalProvider
    from zhrag.providers.model_catalog import AgentModelCandidate

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = ROOT / "indexes" / "tidb"
QUERY_EMBEDDING_PROFILE = "qwen3-embedding-8b-tidb-query-4096-v1"
RERANK_PROFILE = "qwen3-reranker-8b-tidb-v1"
NO_RERANK_PROFILE = "disabled-identity-fused-order-v1"
LIVE_PROFILE = "tidb-docs-exact-rrf10-rerank100to50-v1"
NO_RERANK_SERVICE_PROFILE = "tidb-docs-exact-rrf10-no-rerank-v1"
CACHED_NO_RERANK_SERVICE_PROFILE = "tidb-docs-exact-rrf10-cached-query-no-rerank-v1"
CACHED_QUERY_EMBEDDING_PROFILE = "cached-qwen3-embedding-8b-tidb-query-4096-v1"
QUERY_PROMPT = (
    "Instruct: Given a Chinese question about TiDB, retrieve the documentation "
    "passage that answers it\nQuery:"
)
RERANK_INSTRUCTION = (
    "Given a Chinese question about TiDB, retrieve documentation passages that "
    "contain the evidence needed to answer it."
)
PERSONAL_QUERY_PROMPT = (
    "Instruct: Given a question, retrieve passages from the knowledge library that answer it"
    "\nQuery:"
)
PERSONAL_RERANK_INSTRUCTION = (
    "Given a question, retrieve passages from the knowledge library that contain "
    "the evidence needed to answer it."
)


class _StoreLike(Protocol):
    @property
    def dense_dimensions(self) -> int: ...

    def ensure_collection(self) -> None: ...

    def alias_target(self, alias: str) -> str | None: ...

    def count(self) -> int: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class _CachedQueryEncoder:
    """Serve only query texts already present in a provenance-guarded cache."""

    vectors: Mapping[str, tuple[float, ...]]

    def __post_init__(self) -> None:
        if not self.vectors:
            raise ValueError("query embedding cache is empty")

    def encode(self, query: str) -> tuple[float, ...]:
        try:
            return self.vectors[query]
        except KeyError as exc:
            raise ValueError("query is absent from the cache-backed service profile") from exc


@dataclass(slots=True)
class _IdentityReranker:
    """Preserve fused order without sending passage text to a rerank provider."""

    def score(self, query: str, documents: Sequence[str]) -> tuple[float, ...]:
        return tuple(float(-index) for index in range(len(documents)))


def _reconfigure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=ARTIFACTS)
    parser.add_argument("--env", type=Path, default=ROOT / ".env")
    parser.add_argument("--uri", default=str(ARTIFACTS / "milvus.db"))
    parser.add_argument("--alias", default="tidb_chunks")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--max-concurrency", type=int, default=1)
    parser.add_argument(
        "--query-cache",
        type=Path,
        help=(
            "serve only exact queries in this local embedding cache; implies "
            "--no-rerank and makes the profile provider-free"
        ),
    )
    parser.add_argument(
        "--query-fixture",
        type=Path,
        help="paired local query JSONL for --query-cache (default: sibling queries.jsonl)",
    )
    parser.add_argument(
        "--no-rerank",
        action="store_true",
        help="preserve fused order and do not create or call a rerank client",
    )
    parser.add_argument(
        "--enable-generation",
        action="store_true",
        help="allow paid chat calls through /api/ask; requires LLM_* configuration",
    )
    parser.add_argument("--generation-timeout", type=float, default=60.0)
    parser.add_argument(
        "--generation-stream",
        action="store_true",
        help="assemble complete provider SSE replies before dispatching agent actions",
    )
    parser.add_argument(
        "--enable-agent",
        action="store_true",
        help="enable paid bounded document investigation; requires LLM_* configuration",
    )
    parser.add_argument("--agent-max-steps", type=int, default=10)
    parser.add_argument(
        "--local", action="store_true", help="run the anonymous loopback-only evaluation API"
    )
    library_mode = parser.add_mutually_exclusive_group()
    library_mode.add_argument(
        "--libraries", type=Path, help="JSON manifest of published knowledge library indexes"
    )
    library_mode.add_argument(
        "--managed-libraries",
        nargs="+",
        metavar="ID",
        help="serve these PostgreSQL-managed knowledge libraries",
    )
    parser.add_argument("--origin", help="external origin, e.g. https://rag.example.com")
    parser.add_argument("--web-import-uri", help="enable admin uploads into this Milvus locator")
    parser.add_argument(
        "--directory-originals", type=Path, help="persistent directory for folder-upload originals"
    )
    parser.add_argument(
        "--web-import-writer-connections",
        type=Path,
        help="Milvus write connection JSON for web imports",
    )
    parser.add_argument(
        "--agent-model",
        dest="agent_models",
        action="append",
        default=[],
        help="add a selectable chat model using the same LLM endpoint and key; repeatable",
    )
    parser.add_argument("--agent-max-searches", type=int, default=3)
    parser.add_argument("--agent-max-seconds", type=float, default=180.0)
    parser.add_argument(
        "--agent-generation-retries",
        type=int,
        default=0,
        help="retries after the first Agent chat attempt (0-9); at most 10 total attempts",
    )
    parser.add_argument(
        "--agent-review-answers",
        action="store_true",
        help="experimentally review answer drafts within the existing agent budgets",
    )
    parser.add_argument(
        "--agent-plan-investigation",
        action="store_true",
        help="experimentally gate actions on explicit requirements and missing environment facts",
    )
    parser.add_argument(
        "--generation-retries",
        type=int,
        default=15,
        help="retries after the first chat attempt (0-15); wait 5, 10, ... seconds",
    )
    output_limit = parser.add_mutually_exclusive_group()
    output_limit.add_argument("--generation-max-tokens", type=int, default=2048)
    output_limit.add_argument(
        "--generation-no-token-limit",
        dest="generation_max_tokens",
        action="store_const",
        const=None,
        help="omit the request output-token cap; provider defaults and model limits still apply",
    )
    parser.add_argument("--context-tokens", type=int, default=12_000)
    parser.add_argument("--context-passages", type=int, default=6)
    parser.add_argument(
        "--generation-reasoning-effort",
        choices=("minimal", "low", "medium", "high"),
    )
    return parser.parse_args(argv)


def _build_answerer(args: argparse.Namespace) -> Answerer | None:
    if not args.enable_generation:
        return None
    if args.query_cache is not None:
        raise ValueError("generation is incompatible with query-cache")
    from zhrag.providers.answering import ChatAnswerGenerator  # noqa: PLC0415
    from zhrag.providers.chat import ChatConfig  # noqa: PLC0415
    from zhrag.providers.direct import DIRECT_CONTRACT, DirectTransport  # noqa: PLC0415
    from zhrag.providers.embedding import load_env  # noqa: PLC0415

    return Answerer(
        ChatAnswerGenerator(
            ChatConfig.from_env(load_env(args.env)),
            max_output_tokens=args.generation_max_tokens,
            timeout_seconds=args.generation_timeout,
            reasoning_effort=args.generation_reasoning_effort,
            max_retries=args.generation_retries,
            stream=args.generation_stream,
            transport=None
            if args.generation_stream
            else DirectTransport(args.generation_timeout, 256 * 1024),
            transport_contract=DIRECT_CONTRACT,
        ),
        settings=AnswerSettings(
            max_passages=args.context_passages,
            max_prompt_tokens=args.context_tokens,
        ),
    )


def _agent_settings(args: argparse.Namespace) -> AgentSettings:
    if not 0 <= args.agent_generation_retries <= 9:
        raise ValueError("agent-generation-retries must be in [0, 9] (at most 10 total attempts)")
    return AgentSettings(
        max_steps=args.agent_max_steps,
        max_searches=args.agent_max_searches,
        max_seconds=args.agent_max_seconds,
        max_prompt_tokens=args.context_tokens,
        max_reads=args.context_passages,
        review_answers=args.agent_review_answers,
        plan_investigation=args.agent_plan_investigation,
    )


def _build_agent(
    args: argparse.Namespace,
    retriever: OnlineRetriever,
    *,
    index_identity: str,
    model: str | None = None,
    candidate: AgentModelCandidate | None = None,
) -> DocumentAgent | None:
    if not args.enable_agent:
        return None
    if args.query_cache is not None:
        raise ValueError("agent is incompatible with query-cache")
    # Validate the whole agent budget before credentials are read.
    agent_settings = _agent_settings(args)
    from zhrag.providers.answering import ChatAnswerGenerator  # noqa: PLC0415
    from zhrag.providers.chat import ChatConfig  # noqa: PLC0415
    from zhrag.providers.direct import DIRECT_CONTRACT, DirectTransport  # noqa: PLC0415
    from zhrag.providers.embedding import load_env  # noqa: PLC0415

    settings = retriever.settings
    client_identity = getattr(retriever, "configuration_fingerprint", "")
    if isinstance(retriever, OnlineRetriever) and not client_identity:
        raise ValueError("agent requires an explicit retrieval client configuration")
    identity = profile_fingerprint(
        profile_name=settings.profile_name,
        embedding_profile=settings.embedding_profile,
        rerank_profile=settings.rerank_profile,
        rerank_enabled=settings.rerank_enabled,
        output_limit=settings.output_limit,
        retrieval_settings={
            name: getattr(settings, name)
            for name in (
                "dense_dimensions",
                "arm_depth",
                "fusion_depth",
                "rrf_k",
                "rerank_request_depth",
                "rerank_apply_depth",
                "output_limit",
            )
        },
        published_index_identity=f"{index_identity}:{DIRECT_CONTRACT}:{client_identity}",
    )
    return DocumentAgent(
        retriever,
        ChatAnswerGenerator(
            candidate.config if candidate else ChatConfig.from_env(load_env(args.env), model=model),
            max_output_tokens=candidate.max_output_tokens
            if candidate
            else args.generation_max_tokens,
            timeout_seconds=min(args.generation_timeout, args.agent_max_seconds),
            reasoning_effort=candidate.reasoning_effort
            if candidate
            else args.generation_reasoning_effort,
            # Defaults to one attempt; optional retries are explicit and fingerprinted.
            max_retries=args.agent_generation_retries,
            stream=args.generation_stream,
            transport=None
            if args.generation_stream
            else DirectTransport(min(args.generation_timeout, args.agent_max_seconds), 256 * 1024),
            transport_contract=DIRECT_CONTRACT,
        ),
        retrieval_identity=identity,
        settings=agent_settings,
    )


def _check_agent_models_enabled(args: argparse.Namespace) -> None:
    if args.agent_models and not args.enable_agent:
        raise ValueError("agent-model requires enable-agent")


def _investigation_providers(args: argparse.Namespace) -> dict[str, RetrievalProvider]:
    if not args.enable_agent:
        return {}
    from zhrag.providers.embedding import load_env  # noqa: PLC0415
    from zhrag.service.investigation_providers import siliconflow_provider  # noqa: PLC0415

    key = load_env(args.env).get("SILICONFLOW_API_KEY")
    return {"siliconflow": siliconflow_provider(key)} if key else {}


def _investigation_generation_providers(
    args: argparse.Namespace, models: Mapping[str, DocumentAgent]
) -> GenerationProviders:
    supported = {
        "deepseek-v4.1-flash",
        "deepseek-v4.1-flash-1017",
        "deepseek-ai/deepseek-v4.1-flash",
    }
    deepseek = [model for model in models if model.lower() in supported]
    if not deepseek:
        return {}
    from zhrag.providers.embedding import load_env  # noqa: PLC0415
    from zhrag.service.investigation_providers import (  # noqa: PLC0415
        siliconflow_generation_provider,
    )

    key = load_env(args.env).get("SILICONFLOW_API_KEY")
    if not key:
        return {}
    provider = siliconflow_generation_provider(key)
    return {model: {"siliconflow": provider} for model in deepseek}


def _build_agent_models(
    args: argparse.Namespace, retriever: OnlineRetriever, *, index_identity: str
) -> dict[str, DocumentAgent]:
    _check_agent_models_enabled(args)
    if not args.enable_agent:
        return {}
    _agent_settings(args)
    from zhrag.providers.chat import ChatConfig  # noqa: PLC0415
    from zhrag.providers.embedding import load_env  # noqa: PLC0415
    from zhrag.providers.model_catalog import load_model_catalog  # noqa: PLC0415

    env = load_env(args.env)
    config = ChatConfig.from_env(env)
    catalog = load_model_catalog(
        env,
        default_max_output_tokens=args.generation_max_tokens,
        default_reasoning_effort=args.generation_reasoning_effort,
    )
    models = dict.fromkeys([config.model, *args.agent_models])
    if any(not name.strip() or name != name.strip() or len(name) > 120 for name in models):
        raise ValueError("agent-model must be a nonempty model ID of at most 120 characters")
    if any(candidate.config.model in models for candidate in catalog):
        raise ValueError("ATLAS_MODEL_CATALOG model ID conflicts with an existing agent model")
    result = {}
    for name in models:
        agent = _build_agent(args, retriever, index_identity=index_identity, model=name)
        assert agent is not None
        result[name] = agent
    for candidate in catalog:
        agent = _build_agent(args, retriever, index_identity=index_identity, candidate=candidate)
        assert agent is not None
        result[candidate.config.model] = agent
    return result


def _settings(
    *,
    no_rerank: bool,
    cached_query: bool = False,
    personal: bool = False,
    output_limit: int = 10,
) -> OnlineSettings:
    if cached_query and not no_rerank:
        raise ValueError("cache-backed query embedding requires no-rerank")
    profile_name = LIVE_PROFILE
    embedding_profile = QUERY_EMBEDDING_PROFILE
    rerank_profile = RERANK_PROFILE
    if cached_query:
        profile_name = CACHED_NO_RERANK_SERVICE_PROFILE
        embedding_profile = CACHED_QUERY_EMBEDDING_PROFILE
        rerank_profile = NO_RERANK_PROFILE
    elif no_rerank:
        profile_name = NO_RERANK_SERVICE_PROFILE
        rerank_profile = NO_RERANK_PROFILE
    if personal:
        if cached_query:
            raise ValueError("personal libraries require live query embeddings")
        profile_name = "personal-docs-rrf10-v1" if no_rerank else "personal-docs-rrf10-rerank-v1"
        embedding_profile = "qwen3-embedding-8b-personal-query-4096-v1"
        if not no_rerank:
            rerank_profile = "qwen3-reranker-8b-personal-v1"
    return OnlineSettings.product(
        profile_name=profile_name,
        embedding_profile=embedding_profile,
        rerank_profile=rerank_profile,
        dense_dimensions=DENSE_WIDTH,
        output_limit=output_limit,
        rerank_enabled=not no_rerank,
    )


def _load_cached_queries(  # noqa: PLR0912
    cache: Path,
    queries_path: Path,
) -> _CachedQueryEncoder:
    if not cache.is_file():
        raise ValueError("query embedding cache is missing")
    if not queries_path.is_file():
        raise ValueError("query fixture is missing")
    try:
        validate_embedding_cache(cache, model=EMBEDDING_MODEL, prompt=QUERY_PROMPT)
    except SystemExit as exc:
        raise ValueError("query embedding cache provenance is incompatible") from exc

    id_to_query: dict[str, str] = {}
    for row in read_jsonl(queries_path):
        query_id = row.get("query_id")
        question = row.get("question")
        if not isinstance(query_id, str) or not query_id:
            raise ValueError("query fixture contains an invalid query_id")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("query fixture contains an invalid question")
        if query_id in id_to_query:
            raise ValueError("query fixture contains duplicate query ids")
        id_to_query[query_id] = question.strip()

    vectors_by_id: dict[str, tuple[float, ...]] = {}
    for row in read_jsonl(cache):
        query_id = row.get("doc_id")
        raw_vector = row.get("embedding")
        if not isinstance(query_id, str) or not query_id:
            raise ValueError("query embedding cache contains an invalid id")
        if query_id not in id_to_query:
            continue
        if not isinstance(raw_vector, list) or len(raw_vector) != DENSE_WIDTH:
            raise ValueError("query embedding cache contains an invalid vector width")
        vector: list[float] = []
        for raw_value in raw_vector:
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                raise ValueError("query embedding cache contains a non-numeric value")
            value = float(raw_value)
            if not math.isfinite(value):
                raise ValueError("query embedding cache contains a non-finite value")
            vector.append(value)
        vectors_by_id[query_id] = tuple(vector)
    missing = set(id_to_query) - set(vectors_by_id)
    if missing:
        raise ValueError("query embedding cache is incomplete for the fixture")
    if len(set(id_to_query.values())) != len(id_to_query):
        raise ValueError("query fixture contains duplicate question text")
    return _CachedQueryEncoder(
        {question: vectors_by_id[query_id] for query_id, question in id_to_query.items()}
    )


def _verify_store(
    store: _StoreLike,
    *,
    alias: str,
    state: IngestState,
) -> int:
    if store.dense_dimensions != DENSE_WIDTH:
        raise ValueError("store dense width does not match the service profile")
    target = store.alias_target(alias)
    if target != state.collection_name:
        raise ValueError("Milvus alias target does not match the published state")
    store.ensure_collection()
    count = store.count()
    if count != len(state.chunk_ids()):
        raise ValueError("Milvus row count does not match the published state")
    return count


def _build_retriever(
    args: argparse.Namespace,
    *,
    state: IngestState | None,
    index: SparseIndex | None,
    store: MilvusStore,
) -> tuple[OnlineRetriever, ServiceInfo]:
    # Provider imports stay below the artifact and Milvus validation boundary so
    # clean module import remains side-effect-free and a broken local publication
    # fails before credentials are read.
    from zhrag.providers.direct import DIRECT_CONTRACT, DirectTransport  # noqa: PLC0415
    from zhrag.providers.http import (  # noqa: PLC0415
        MAX_RETRY_AFTER,
        RETRY_STATUS,
        backoff_seconds,
    )
    from zhrag.retrieval.adapters import (  # noqa: PLC0415 - provider boundary
        SparseQueryAdapter,
    )

    if state is None:
        published_chunk_count = None
    elif args.alias is None:
        assert index is not None
        verify_publication(store, state, index)
        published_chunk_count = index.document_count
    else:
        published_chunk_count = _verify_store(store, alias=args.alias, state=state)
    cached_query = args.query_cache is not None
    personal = state is None or state.scope == PERSONAL_LIBRARY_SCOPE
    query_prompt = PERSONAL_QUERY_PROMPT if personal else QUERY_PROMPT
    rerank_instruction = PERSONAL_RERANK_INSTRUCTION if personal else RERANK_INSTRUCTION
    client_contract: dict[str, Any] = {
        "contract": "retrieval-clients-v1",
        "transport": DIRECT_CONTRACT,
        "retry_status": sorted(RETRY_STATUS),
        "max_retry_after": MAX_RETRY_AFTER,
        "embedding": "cached" if cached_query else None,
        "rerank": "disabled" if args.no_rerank else None,
    }
    if cached_query:
        fixture = args.query_fixture or args.query_cache.parent / "queries.jsonl"
        embedding: Any = _load_cached_queries(
            args.query_cache,
            fixture,
        )
    else:
        from zhrag.providers.embedding import (  # noqa: PLC0415 - composition boundary
            EmbeddingClient,
            EmbeddingConfig,
            load_env,
        )
        from zhrag.retrieval.adapters import (  # noqa: PLC0415 - provider boundary
            DenseQueryAdapter,
        )

        if not args.env.is_file():
            raise ValueError(".env is missing")
        env = load_env(args.env)
        embedding_config = EmbeddingConfig.from_env(env)
        if embedding_config.model != EMBEDDING_MODEL:
            raise ValueError("embedding model does not match the published embedding profile")
        embedding_transport = DirectTransport(60)
        embedding_client = EmbeddingClient(
            embedding_config, transport=embedding_transport, log=lambda _message: None
        )
        embedding = DenseQueryAdapter(embedding_client, prompt=query_prompt, dimensions=DENSE_WIDTH)
        client_contract["embedding"] = {
            "model": embedding_config.model,
            "endpoint": embedding_config.url,
            "prompt": embedding.prompt,
            "dimensions": embedding.dimensions,
            "transport": asdict(embedding_transport),
            "attempts": embedding_client.retries,
            "backoff": [backoff_seconds(i) for i in range(embedding_client.retries)],
        }
    settings = _settings(no_rerank=args.no_rerank, cached_query=cached_query, personal=personal)
    reranker: PassageReranker
    if args.no_rerank:
        reranker = _IdentityReranker()
    else:
        from zhrag.providers.http import JsonClient  # noqa: PLC0415
        from zhrag.providers.rerank import (  # noqa: PLC0415 - composition boundary
            RerankClient,
            RerankConfig,
        )
        from zhrag.retrieval.adapters import (  # noqa: PLC0415 - provider boundary
            RerankAdapter,
        )

        rerank_config = RerankConfig.from_env(env)
        rerank_transport = DirectTransport(60)
        rerank_http = JsonClient(
            url=rerank_config.endpoint,
            key=rerank_config.api_key,
            transport=rerank_transport,
            log=lambda _message: None,
        )
        reranker = RerankAdapter(
            RerankClient(rerank_config, rerank_http), instruction=rerank_instruction
        )
        client_contract["rerank"] = {
            "model": rerank_config.model,
            "endpoint": rerank_http.url,
            "instruction": rerank_instruction,
            "transport": asdict(rerank_transport),
            "attempts": rerank_http.retries,
            "backoff": [backoff_seconds(i) for i in range(rerank_http.retries)],
        }
    retriever = OnlineRetriever(
        settings=settings,
        dense_encoder=embedding,
        sparse_encoder=SparseQueryAdapter(index) if index is not None else _UnpublishedSparse(),
        store=store,
        reranker=reranker,
        configuration_fingerprint=fingerprint(client_contract),
        published_chunk_count=(
            published_chunk_count if args.alias is None or args.libraries is not None else None
        ),
    )
    return retriever, ServiceInfo(
        profile_name=settings.profile_name,
        embedding_profile=settings.embedding_profile,
        rerank_profile=settings.rerank_profile,
        rerank_enabled=settings.rerank_enabled,
    )


def _direct_loopback() -> None:
    """Milvus uses gRPC; keep its local connection out of proxy discovery too."""
    for name in ("no_proxy", "NO_PROXY"):
        values = [part.strip() for part in os.environ.get(name, "").split(",") if part.strip()]
        os.environ[name] = ",".join(dict.fromkeys([*values, "127.0.0.1", "localhost", "::1"]))


@dataclass(frozen=True, slots=True)
class _LibraryIndex:
    id: str
    artifacts: Path
    uri: str
    alias: str


def _library_indexes(path: Path) -> list[_LibraryIndex]:
    rows = read_json(path)
    if not isinstance(rows, list) or not rows:
        raise ValueError("libraries must be a non-empty JSON array")
    indexes: list[_LibraryIndex] = []
    ids: set[str] = set()
    directories: set[Path] = set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"id", "artifacts", "uri", "alias"}
            or any(not isinstance(value, str) or not value.strip() for value in row.values())
        ):
            raise ValueError("each library requires id, artifacts, uri and alias")
        directory = (path.parent / row["artifacts"]).resolve()
        uri = (
            row["uri"].rstrip("/")
            if "://" in row["uri"]
            else str((path.parent / row["uri"]).resolve())
        )
        if directory in directories or row["id"] in ids:
            raise ValueError("library IDs and sparse artifact directories must be unique")
        ids.add(row["id"])
        directories.add(directory)
        indexes.append(_LibraryIndex(row["id"], directory, uri, row["alias"]))
    return indexes


def _assemble_libraries(
    args: argparse.Namespace,
    stack: ExitStack,
    indexes: list[_LibraryIndex],
    connections: MilvusConnections,
) -> dict[str, LibraryRuntime]:
    runtimes = {}
    collections: set[tuple[str, str, str]] = set()
    for entry in indexes:
        state, sparse = _load_published_artifacts(entry.artifacts)
        connection = connections.resolve(entry.uri)
        physical = (connection.uri, connection.database, state.collection_name)
        if physical in collections:
            raise ValueError("knowledge libraries must have separate Milvus collections")
        collections.add(physical)
        store = MilvusStore(connection.config(state.collection_name, DENSE_WIDTH))
        stack.callback(store.close)
        library_args = argparse.Namespace(**vars(args))
        library_args.alias = entry.alias
        retriever, _ = _build_retriever(library_args, state=state, index=sparse, store=store)
        snapshot = _investigation_snapshot(state)
        runtimes[entry.id] = LibraryRuntime(
            retriever,
            snapshot,
            _build_agent_models(args, retriever, index_identity=snapshot),
        )
    return runtimes


class _UnpublishedSparse:
    def encode(self, _query: str) -> tuple[()]:
        raise RuntimeError("cannot query an unpublished library")


def _configure_imports(
    args: argparse.Namespace, registry: ReleaseRegistry, connections: MilvusConnections
) -> LibraryImports | None:
    if args.web_import_uri is None:
        if args.web_import_writer_connections is not None:
            raise ValueError("writer connections require web import to be enabled")
        return None
    if not args.managed_libraries or args.query_cache is not None:
        raise ValueError("web import requires managed libraries and live embedding")

    from zhrag.providers.direct import DirectTransport  # noqa: PLC0415
    from zhrag.providers.embedding import (  # noqa: PLC0415
        EmbeddingClient,
        EmbeddingConfig,
        load_env,
    )

    locator = normalize_milvus_locator(args.web_import_uri)
    reader = connections.resolve(locator)
    writer = MilvusConnections.read(args.web_import_writer_connections).resolve(
        locator, require_mapping="://" in reader.uri
    )
    if (reader.uri, reader.database) != (writer.uri, writer.database):
        raise ValueError("the reader and writer must resolve to the same import storage")
    writer.config("zhrag_import", DENSE_WIDTH)
    client = EmbeddingClient(
        EmbeddingConfig.from_env(load_env(args.env)),
        transport=DirectTransport(25),
        retries=1,
        log=lambda _message: None,
    )
    return LibraryImports(registry, connections, locator, writer, client)


class _ManagedRuntimes:
    def __init__(
        self,
        registry: ReleaseRegistry,
        args: argparse.Namespace,
        stack: ExitStack,
        connections: MilvusConnections,
        imports: LibraryImports | None,
    ):
        self.registry = registry
        self.imports = imports
        self.unpublished: LibraryRuntime | None = None
        self.args = argparse.Namespace(**vars(args))
        self.args.alias = None
        self.stack = stack
        self.connections = connections
        self.cache: dict[tuple[str, str], LibraryRuntime] = {}
        self.indexes: dict[tuple[str, str], tuple[MilvusStore, int]] = {}
        self.lock = Lock()
        self.catalog: LibraryCatalog | None = None

    def load(self, library: str, version: str) -> LibraryRuntime:
        key = (library, version)
        with self.lock:
            existing = self.cache.get(key)
            if existing is not None:
                return existing
            release = self.registry.get(library, version)
            state, index = release.artifacts()
            connection = self.connections.resolve(release.uri)
            for locator in self.registry.collection_locators(release.collection):
                if locator != release.uri:
                    other = self.connections.resolve(locator)
                    if (other.uri, other.database) == (connection.uri, connection.database):
                        raise ValueError("managed releases resolve to the same physical collection")
            store = MilvusStore(connection.config(release.collection, DENSE_WIDTH))
            with ExitStack() as opening:
                opening.callback(store.close)
                retriever, _ = _build_retriever(self.args, state=state, index=index, store=store)
                models = _build_agent_models(self.args, retriever, index_identity=release.snapshot)
                runtime = LibraryRuntime(retriever, release.snapshot, models, version)
                self.stack.enter_context(opening.pop_all())
            self.cache[key] = runtime
            self.indexes[key] = (store, index.document_count)
            return runtime

    def current(self, library: str) -> LibraryRuntime:
        version = self.registry.active(library).version
        if version is not None:
            return self.load(library, version)
        if self.imports is None:
            raise ValueError("managed knowledge library has no active release")
        with self.lock:
            if self.unpublished is None:
                # Provide the configured UI capabilities before the first upload.
                # SharedService.select guards queries until a release is active.
                connection = self.connections.resolve(self.imports.locator)
                store = MilvusStore(connection.config("zhrag_unpublished", DENSE_WIDTH))
                self.stack.callback(store.close)
                retriever, _ = _build_retriever(self.args, state=None, index=None, store=store)
                models = _build_agent_models(self.args, retriever, index_identity="unpublished")
                self.unpublished = LibraryRuntime(retriever, "unpublished", models)
            return self.unpublished

    def historical(self, library: str, version: str | None, snapshot: str) -> LibraryRuntime:
        if self.catalog is not None and library not in self.catalog:
            raise ValueError("managed knowledge library is not mounted in this deployment")
        version = version or self.registry.version_for_snapshot(library, snapshot)
        return self.load(library, version) if version else self.current(library)

    def readiness(self) -> None:
        for library in self.catalog if self.catalog is not None else self.args.managed_libraries:
            runtime = self.current(library)
            if runtime.version is None:
                continue
            store, expected = self.indexes[(library, runtime.version)]
            if store.count() != expected:
                raise ValueError("active Milvus collection row count changed")


def _configure_app(args: argparse.Namespace, stack: ExitStack) -> tuple[ServiceInfo, Any]:
    loopback = args.host in {"127.0.0.1", "::1", "localhost"}
    if args.local:
        if (
            not loopback
            or args.libraries
            or args.managed_libraries
            or args.origin
            or args.web_import_uri is not None
            or args.web_import_writer_connections is not None
            or args.directory_originals is not None
        ):
            raise ValueError("anonymous local mode requires a loopback bind")
        state, index = _load_published_artifacts(args.artifacts)
        store = MilvusStore(MilvusConfig(args.uri, state.collection_name, DENSE_WIDTH))
        stack.callback(store.close)
        retriever, info = _build_retriever(args, state=state, index=index, store=store)
        snapshot = _investigation_snapshot(state)
        models = _build_agent_models(args, retriever, index_identity=snapshot)
        return info, create_app(
            retriever,
            info=info,
            max_concurrency=args.max_concurrency,
            answerer=_build_answerer(args),
            agent=next(iter(models.values()), None),
            agent_models=models,
            retrieval_providers=_investigation_providers(args),
            generation_providers=_investigation_generation_providers(args, models),
            published_index_identity=snapshot,
        )

    dsn = os.environ.get("ZHRAG_DATABASE_URL")
    if not dsn or not (args.managed_libraries or args.libraries):
        raise ValueError("shared service requires ZHRAG_DATABASE_URL and configured libraries")
    if not loopback and not (args.origin or "").startswith("https://"):
        raise ValueError("a non-loopback shared service requires an HTTPS origin")
    listen_host = "[::1]" if args.host == "::1" else args.host
    origin = args.origin or f"http://{listen_host}:{args.port}"
    identity = IdentityStore(Postgres(dsn))
    identity.database.migrate()
    registry = ReleaseRegistry(identity.database)
    connections = MilvusConnections.from_env()
    imports = _configure_imports(args, registry, connections)
    directories = None
    if args.directory_originals is not None:
        if imports is None:
            raise ValueError("--directory-originals requires --web-import-uri")
        directories = DirectoryIngestion(registry, args.directory_originals)
    if args.managed_libraries:
        managed = _ManagedRuntimes(registry, args, stack, connections, imports)
        libraries: Mapping[str, LibraryRuntime]
        if imports is not None:
            service_key = fingerprint(
                [
                    sorted(args.managed_libraries),
                    imports.locator,
                    imports.writer.uri,
                    imports.writer.database,
                ]
            )
            libraries = LibraryCatalog(
                identity.database, args.managed_libraries, service_key, managed.current
            )
            managed.catalog = libraries
        else:
            libraries = {library: managed.current(library) for library in args.managed_libraries}
        shared = SharedService(
            identity,
            libraries,
            origin,
            managed.current,
            managed.historical,
            managed.readiness,
            library_imports=imports,
            directory_ingestion=directories,
        )
    else:
        library_indexes = _library_indexes(args.libraries)
        identity.require_registered_libraries({entry.id for entry in library_indexes})
        if any(registry.active(entry.id).version is not None for entry in library_indexes):
            raise ValueError("registered releases require --managed-libraries")
        libraries = _assemble_libraries(args, stack, library_indexes, connections)
        shared = SharedService(identity, libraries, origin)
    primary = next(iter(shared.libraries.values()))
    settings = primary.retriever.settings
    info = ServiceInfo(
        settings.profile_name,
        settings.embedding_profile,
        settings.rerank_profile,
        settings.rerank_enabled,
    )
    return info, create_app(
        primary.retriever,
        info=info,
        max_concurrency=args.max_concurrency,
        answerer=_build_answerer(args),
        published_index_identity=primary.snapshot,
        shared=shared,
        retrieval_providers=_investigation_providers(args),
        generation_providers=_investigation_generation_providers(args, primary.models),
    )


def main(argv: list[str] | None = None) -> int:
    _reconfigure_streams()
    args = _parse_args(argv)
    try:
        if not 1 <= args.port <= 65_535:
            raise ValueError("port must be between 1 and 65535")
        if args.max_concurrency < 1:
            raise ValueError("max-concurrency must be positive")
        if args.query_cache is not None and not args.no_rerank:
            raise ValueError("query-cache requires --no-rerank")
        if args.query_fixture is not None and args.query_cache is None:
            raise ValueError("query-fixture requires --query-cache")
        if args.enable_generation and args.query_cache is not None:
            raise ValueError("generation is incompatible with query-cache")
        if args.enable_agent and args.query_cache is not None:
            raise ValueError("agent is incompatible with query-cache")
        _check_agent_models_enabled(args)
        if args.enable_agent:
            _agent_settings(args)
        if not math.isfinite(args.generation_timeout) or not 0 < args.generation_timeout <= 300:
            raise ValueError("generation-timeout must be in (0, 300]")
        if not 0 <= args.generation_retries <= 15:
            raise ValueError("generation-retries must be in [0, 15]")
        if args.generation_max_tokens is not None and not 1 <= args.generation_max_tokens <= 8_192:
            raise ValueError("generation-max-tokens must be in [1, 8192]")
        AnswerSettings(max_passages=args.context_passages, max_prompt_tokens=args.context_tokens)
        _direct_loopback()
        with ExitStack() as stack:
            info, app = _configure_app(args, stack)
            from zhrag.service.server import create_server  # noqa: PLC0415

            mode = (
                "cached-no-rerank"
                if args.query_cache is not None
                else "no-rerank"
                if args.no_rerank
                else "live-rerank"
            )
            print(
                f"serving {info.profile_name} ({mode}) at "
                f"http://{args.host}:{args.port} with one worker"
            )
            create_server(
                app,
                host=args.host,
                port=args.port,
                workers=1,
                log_config=None,
                access_log=False,
            ).run()
    except (OSError, RuntimeError, ValueError, DatabaseError) as exc:
        # Composition errors may contain local paths or vendor payload fragments.
        # The console receives only the exception class and a curated public hint;
        # request handlers use their own fixed machine-readable errors.
        print(f"! service startup failed ({type(exc).__name__})")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
