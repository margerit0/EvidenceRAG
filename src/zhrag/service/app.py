"""FastAPI application factory with no provider or database composition policy.

The online retriever is deliberately synchronous: its embedding, Milvus, and
rerank clients are blocking. The HTTP boundary runs it in Starlette's threadpool
and admits only a bounded number of requests, so one slow provider cannot turn
Milvus Lite's single local database into an unbounded work queue.
"""

from __future__ import annotations

import asyncio
import inspect
import math
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Annotated, Literal, Protocol

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import contextmanager_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.staticfiles import StaticFiles

from zhrag.access_control import access_control
from zhrag.agent import AGENT_MESSAGES, DocumentAgent
from zhrag.agent_progress import AgentProgress
from zhrag.answering import PUBLIC_MESSAGES, Answerer, AnswerOutcome, AnswerStatus
from zhrag.identity import AccessDenied, AuditEvent, Principal
from zhrag.investigation_executor import (
    GenerationProviders,
    InvestigationExecutor,
    InvestigationProfile,
    RetrievalProvider,
)
from zhrag.investigation_store import InvestigationStore
from zhrag.io_utils import read_text
from zhrag.retrieval.online import OnlineRetrievalResult, OnlineRetriever, StageTimings
from zhrag.service.access import (
    LibraryRuntime,
    SharedService,
    correlation,
    install_access,
    principal,
)
from zhrag.service.agent_stream import ProgressFeed
from zhrag.service.cross_library import install_cross_library
from zhrag.service.document_view import safe_source_url
from zhrag.service.investigations import install_investigations
from zhrag.service.observability import TraceRecorder, TraceSink, profile_fingerprint
from zhrag.service.quick_answers import QuickAnswers, TurnHistory, install_quick_answer_details
from zhrag.store.base import MetadataValue

__all__ = ["ServiceInfo", "create_app"]

QUERY_MAX_LENGTH = 2_000
DISPLAY_TEXT_MAX_LENGTH = 4_000
_ALLOWED_METADATA = frozenset(
    {
        "approx_tokens",
        "category",
        "collection",
        "heading_path",
        "path",
        "source_url",
        "theme",
    }
)


@dataclass(frozen=True, slots=True)
class ServiceInfo:
    """Non-secret deployment metadata exposed by the health endpoint."""

    profile_name: str
    embedding_profile: str
    rerank_profile: str
    rerank_enabled: bool

    def __post_init__(self) -> None:
        for name in ("profile_name", "embedding_profile", "rerank_profile"):
            if not getattr(self, name):
                raise ValueError(f"{name} must be non-empty")


class SearchRequest(BaseModel):
    """The only accepted request fields for one retrieval."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: Annotated[str, Field(min_length=1, max_length=QUERY_MAX_LENGTH)]
    library_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    top_k: Annotated[int, Field(strict=True, ge=1)] | None = None


class QuickAskRequest(SearchRequest):
    query: Annotated[str, Field(min_length=1, max_length=QUERY_MAX_LENGTH, pattern=r"^[^\x00]+$")]
    library_id: Annotated[str, Field(min_length=1, max_length=64)]
    previous_turn_id: uuid.UUID | None = None
    request_id: uuid.UUID | None = None


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    profile_name: str
    embedding_profile: str
    rerank_profile: str
    rerank_enabled: bool
    max_concurrency: int


class TimingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dense_encode_seconds: float
    sparse_encode_seconds: float
    dense_search_seconds: float
    sparse_search_seconds: float
    fusion_seconds: float
    fetch_seconds: float
    rerank_seconds: float
    total_seconds: float


class PassageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rank: int
    fused_rank: int
    rerank_score: float
    doc_id: str
    source_key: str
    ordinal: int
    metadata: dict[str, MetadataValue]
    text: str
    text_truncated: bool


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile_name: str
    embedding_profile: str
    rerank_profile: str
    rerank_enabled: bool
    passages: list[PassageResponse]
    timings: TimingResponse


class NamedOptionResponse(BaseModel):
    id: str
    name: str


class GenerationProviderResponse(NamedOptionResponse):
    model_name: str


class AgentModelResponse(NamedOptionResponse):
    generation_providers: list[GenerationProviderResponse] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class CapabilitiesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generation_enabled: bool
    output_limit: int
    generation_profile: str | None
    agent_enabled: bool = False
    agent_profile: str | None = None
    agent_streaming: bool = False
    agent_persistence: bool = False
    identity_required: bool = Field(default=False, exclude_if=lambda value: not value)
    agent_models: list[AgentModelResponse] = Field(default_factory=list)
    default_agent_model: str | None = None
    agent_retrieval_providers: list[NamedOptionResponse] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class InvestigateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: Annotated[str, Field(min_length=1, max_length=QUERY_MAX_LENGTH)]
    library_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    model: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    retrieval_provider: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    generation_provider: Annotated[str, Field(min_length=1, max_length=64)] | None = None


class AnswerBlockResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    citations: list[int]


class AnswerSourceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citation_id: int
    rank: int
    title: str
    text: str
    source_url: str | None


class ContextResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_count: int
    skipped_budget_count: int
    prompt_estimated_tokens: int


class AskResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: AnswerStatus
    message: str
    blocks: list[AnswerBlockResponse]
    sources: list[AnswerSourceResponse]
    retrieval: SearchResponse
    generation_profile: str
    context: ContextResponse
    generation_seconds: float
    total_seconds: float


class QuickAnswerSource(AnswerSourceResponse):
    original_url: str | None = None


class QuickAskResponse(BaseModel):
    turn_id: uuid.UUID
    library_release: str | None
    library_snapshot: str
    status: AnswerStatus
    message: str
    blocks: list[AnswerBlockResponse]
    sources: list[QuickAnswerSource]
    generation_profile: str
    total_seconds: float


def _quick_result(
    output: AskResponse, turn_id: uuid.UUID, library: LibraryRuntime, *, originals: bool
) -> tuple[QuickAskResponse, dict[int, tuple[str, str]]]:
    cited_ids = {citation for block in output.blocks for citation in block.citations}
    passages = {passage.rank: passage for passage in output.retrieval.passages}
    sources: list[QuickAnswerSource] = []
    refs: dict[int, tuple[str, str]] = {}
    for source in output.sources:
        if source.citation_id not in cited_ids:
            continue
        passage = passages[source.rank]
        original_url = None
        refs[source.citation_id] = (passage.source_key, passage.doc_id)
        if originals and library.version and passage.source_key.startswith("directory-"):
            original_url = f"/api/quick-answers/{turn_id}/citations/{source.citation_id}/document"
        sources.append(QuickAnswerSource(**source.model_dump(), original_url=original_url))
    return QuickAskResponse(
        turn_id=turn_id,
        library_release=library.version,
        library_snapshot=library.snapshot,
        status=output.status,
        message=output.message,
        blocks=output.blocks,
        sources=sources,
        generation_profile=output.generation_profile,
        total_seconds=output.total_seconds,
    ), refs


def _follow_up_search(query: str, history: TurnHistory) -> str:
    budget = min(800, QUERY_MAX_LENGTH - len(query))
    context = "\n".join(f"{question}\n{answer[:150]}" for question, answer in reversed(history))
    return f"{query}\n{context[: budget - 1]}" if budget > 1 and context else query


class _RetrieverLike(Protocol):
    settings: object

    def retrieve(self, query: str) -> OnlineRetrievalResult: ...


SearchRunner = Callable[[str], OnlineRetrievalResult | Awaitable[OnlineRetrievalResult]]


@dataclass(slots=True)
class _AdmissionGate:
    """Atomic fail-fast admission around a bounded number of active requests."""

    limit: int
    _active: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def try_acquire(self) -> bool:
        with self._lock:
            if self._active >= self.limit:
                return False
            self._active += 1
            return True

    def release(self) -> None:
        with self._lock:
            if self._active < 1:
                raise RuntimeError("admission gate released without an active request")
            self._active -= 1


def _no_store_headers() -> dict[str, str]:
    return {"Cache-Control": "no-store"}


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content=ErrorResponse(code=code, message=message).model_dump(),
        headers=_no_store_headers(),
    )


def _metadata_allowlist(
    metadata: Mapping[str, MetadataValue],
) -> dict[str, MetadataValue]:
    return {key: metadata[key] for key in sorted(_ALLOWED_METADATA & metadata.keys())}


def _timing_values(timings: StageTimings) -> dict[str, float]:
    values = {name: float(getattr(timings, name)) for name in TimingResponse.model_fields}
    if any(not math.isfinite(value) or value < 0 for value in values.values()):
        raise RuntimeError("retriever returned invalid stage timings")
    return values


def _timings_response(timings: StageTimings) -> TimingResponse:
    return TimingResponse(**_timing_values(timings))


def _search_response(
    result: OnlineRetrievalResult,
    *,
    info: ServiceInfo,
    top_k: int,
) -> SearchResponse:
    if (
        result.profile_name != info.profile_name
        or result.embedding_profile != info.embedding_profile
        or result.rerank_profile != info.rerank_profile
    ):
        raise RuntimeError("retriever profile changed after service composition")
    rows: list[PassageResponse] = []
    for row in result.passages[:top_k]:
        passage = row.passage
        text = passage.text[:DISPLAY_TEXT_MAX_LENGTH]
        rows.append(
            PassageResponse(
                rank=row.rank,
                fused_rank=row.fused_rank,
                rerank_score=row.rerank_score,
                doc_id=passage.doc_id,
                source_key=passage.source_key,
                ordinal=passage.ordinal,
                metadata=_metadata_allowlist(passage.metadata),
                text=text,
                text_truncated=len(text) < len(passage.text),
            )
        )
    return SearchResponse(
        profile_name=result.profile_name,
        embedding_profile=result.embedding_profile,
        rerank_profile=result.rerank_profile,
        rerank_enabled=info.rerank_enabled,
        passages=rows,
        timings=_timings_response(result.timings),
    )


def _default_info(retriever: OnlineRetriever) -> ServiceInfo:
    settings = retriever.settings
    return ServiceInfo(
        profile_name=settings.profile_name,
        embedding_profile=settings.embedding_profile,
        rerank_profile=settings.rerank_profile,
        rerank_enabled=settings.rerank_enabled,
    )


def _trace_retrieval_settings(settings: object) -> dict[str, object]:
    names = (
        "dense_dimensions",
        "arm_depth",
        "fusion_depth",
        "rrf_k",
        "rerank_request_depth",
        "rerank_apply_depth",
        "output_limit",
    )
    return {name: getattr(settings, name) for name in names}


def _ask_response(
    outcome: AnswerOutcome,
    retrieval: SearchResponse,
    *,
    total_seconds: float,
) -> AskResponse:
    sources = [
        AnswerSourceResponse(
            citation_id=row.citation_id,
            rank=row.ranked.rank,
            title=row.title,
            text=row.ranked.passage.text,
            source_url=safe_source_url(row.ranked.passage.metadata.get("source_url")),
        )
        for row in outcome.context.evidence
    ]
    return AskResponse(
        status=outcome.status,
        message=PUBLIC_MESSAGES[outcome.status],
        blocks=[
            AnswerBlockResponse(text=b.text, citations=list(b.citations)) for b in outcome.blocks
        ],
        sources=sources,
        retrieval=retrieval,
        generation_profile=outcome.profile_fingerprint,
        context=ContextResponse(
            evidence_count=len(sources),
            skipped_budget_count=outcome.context.skipped_budget_count,
            prompt_estimated_tokens=outcome.context.prompt_estimated_tokens,
        ),
        generation_seconds=outcome.generation_seconds,
        total_seconds=total_seconds,
    )


def create_app(  # noqa: PLR0912, PLR0915
    retriever: OnlineRetriever,
    *,
    info: ServiceInfo | None = None,
    static_dir: Path | None = None,
    frontend_dir: Path | None = None,
    max_concurrency: int = 1,
    search_runner: SearchRunner | None = None,
    answerer: Answerer | None = None,
    agent: DocumentAgent | None = None,
    agent_models: Mapping[str, DocumentAgent] | None = None,
    retrieval_providers: Mapping[str, RetrievalProvider] | None = None,
    generation_providers: GenerationProviders | None = None,
    trace_sink: TraceSink | None = None,
    published_index_identity: str | None = None,
    shared: SharedService | None = None,
) -> FastAPI:
    """Create an app around an already-composed retriever.

    Importing this module and calling this factory neither reads ``.env`` nor
    opens Milvus. The composition root owns those side effects and may inject an
    async runner in tests; production uses the threadpool-backed default.
    """
    if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int):
        raise TypeError("max_concurrency must be an integer")
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be positive")
    service_info = info or _default_info(retriever)
    settings = retriever.settings
    if (
        service_info.profile_name != settings.profile_name
        or service_info.embedding_profile != settings.embedding_profile
        or service_info.rerank_profile != settings.rerank_profile
        or service_info.rerank_enabled != settings.rerank_enabled
    ):
        raise ValueError("service info does not match retriever settings")
    output_limit = settings.output_limit
    if agent is not None and agent.retriever is not retriever:
        raise ValueError("agent must share the service retriever and admission gate")
    models = dict(agent_models or {})
    if any(
        not isinstance(name, str)
        or not name.strip()
        or name != name.strip()
        or len(name) > 120
        or value.retriever is not retriever
        for name, value in models.items()
    ):
        raise ValueError("model choices must have valid IDs and share the service retriever")
    if shared is not None:
        if search_runner is not None or agent is not None or models:
            raise ValueError("shared service models and retrieval must come from library runtimes")
        primary = next(iter(shared.libraries.values()))
        models = dict(primary.models)
        agent = next(iter(models.values()), None)
    default_model = next((name for name, value in models.items() if value is agent), None)
    if models and (agent is None or default_model is None):
        raise ValueError("the default agent must belong to the model choices")
    providers = dict(retrieval_providers or {}) if agent is not None else {}
    generators = dict(generation_providers or {})
    model_labels = {
        "deepseek-v4.1-flash": "DeepSeek V4.1 Flash",
        "deepseek-v4.1-flash-1017": "DeepSeek V4.1 Flash 1017",
        "z-ai/glm-5.3": "GLM 5.3",
    }
    resolved_static = static_dir or Path(__file__).resolve().parent / "static"
    index_path = resolved_static / "index.html"
    runner = search_runner
    recorder = TraceRecorder(
        trace_sink,
        profile_name=service_info.profile_name,
        profile_fingerprint_value=profile_fingerprint(
            profile_name=service_info.profile_name,
            embedding_profile=service_info.embedding_profile,
            rerank_profile=service_info.rerank_profile,
            rerank_enabled=service_info.rerank_enabled,
            output_limit=output_limit,
            retrieval_settings=_trace_retrieval_settings(settings),
            published_index_identity=published_index_identity,
        ),
        rerank_enabled=service_info.rerank_enabled,
    )

    executor: InvestigationExecutor | None = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if executor:
            executor.start()
        try:
            yield
        finally:
            if executor:
                await asyncio.to_thread(executor.close)

    app = FastAPI(
        title="zhrag TiDB retrieval service",
        version="1",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.retriever = retriever
    app.state.service_info = service_info
    app.state.max_concurrency = max_concurrency
    app.state.admission = _AdmissionGate(max_concurrency)
    quick_answers = None
    if shared is not None:
        shared.identity.database.migrate()
        store = InvestigationStore(shared.identity.database)
        install_access(app, shared, store)
        install_cross_library(app, shared, answerer, app.state.admission)
        quick_answers = QuickAnswers(shared.identity.database)
        install_quick_answer_details(app, shared, quick_answers)
        if shared.library_imports is not None:
            from zhrag.library_catalog import LibraryCatalog  # noqa: PLC0415
            from zhrag.service.library_imports import install_library_imports  # noqa: PLC0415

            install_library_imports(
                app,
                shared.library_imports,
                shared.libraries,
                shared.directory_ingestion,
                catalog=shared.libraries if isinstance(shared.libraries, LibraryCatalog) else None,
            )
        from zhrag.service.investigation_scope import historical_profile  # noqa: PLC0415

        def resolve_profile(
            library_id: str, version: str | None, snapshot: str
        ) -> InvestigationProfile:
            return historical_profile(shared, library_id, version, snapshot)

        profiles = {
            library_id: InvestigationProfile(library.snapshot, library.models, library.version)
            for library_id, library in shared.libraries.items()
            if library.models
        }
        if profiles:
            executor = InvestigationExecutor(
                store,
                profiles,
                app.state.admission,
                historical_profile=resolve_profile,
                library_ids=shared.libraries,
                retrieval_providers=providers,
                generation_providers=generators,
            )
            app.state.investigations = executor
            install_investigations(app, executor, shared)

    async def scope(
        request: Request,
        library_id: str | None,
    ) -> tuple[LibraryRuntime | None, Callable[[], None] | None]:
        if shared is None:
            return None, None
        actor = principal(request)
        library = await run_in_threadpool(shared.select, actor, library_id)
        assert library_id is not None
        identity = shared.identity
        return library, lambda: identity.authorize(actor, library_id)

    async def retrieve(
        query: str,
        library: LibraryRuntime | None,
        guard: Callable[[], None] | None,
    ) -> OnlineRetrievalResult:
        with access_control(guard):
            if runner is None:
                target = library.retriever if library else retriever
                return await run_in_threadpool(target.retrieve, query)
            value = runner(query)
            return await value if inspect.isawaitable(value) else value

    # Keep shielded work alive when its HTTP caller disconnects.
    pending_asks: set[asyncio.Task[AskResponse | JSONResponse]] = set()
    pending_investigations: set[asyncio.Task[JSONResponse]] = set()

    @app.get("/api/capabilities", response_model=CapabilitiesResponse)
    async def capabilities(response: Response) -> CapabilitiesResponse:
        response.headers.update(_no_store_headers())
        return CapabilitiesResponse(
            generation_enabled=answerer is not None,
            output_limit=output_limit,
            generation_profile=answerer.profile_fingerprint if answerer else None,
            agent_enabled=agent is not None,
            agent_profile=agent.profile_fingerprint if agent else None,
            agent_streaming=agent is not None,
            agent_persistence=executor is not None,
            identity_required=shared is not None,
            agent_models=[
                AgentModelResponse(
                    id=name,
                    name=model_labels.get(name.lower(), name),
                    generation_providers=[
                        GenerationProviderResponse(
                            id=provider_id, name=provider.name, model_name=provider.model_name
                        )
                        for provider_id, provider in generators.get(name, {}).items()
                    ],
                )
                for name in models
            ],
            default_agent_model=default_model,
            agent_retrieval_providers=[
                NamedOptionResponse(id=name, name={"siliconflow": "硅基流动"}.get(name, name))
                for name in providers
            ],
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        _request: Request,
        _exc: RequestValidationError,
    ) -> JSONResponse:
        span = recorder.start_span()
        span.end(status_code=422, outcome="invalid_request")
        return _error(422, "invalid_request", "The request body is invalid.")

    @app.get("/", include_in_schema=False, response_model=None)
    async def index() -> FileResponse | JSONResponse | RedirectResponse:
        if shared is not None:
            return RedirectResponse("/workbench/", headers=_no_store_headers())
        if not index_path.is_file():
            return _error(404, "static_unavailable", "The web interface is unavailable.")
        return FileResponse(index_path, headers=_no_store_headers())

    @app.get("/healthz", response_model=HealthResponse)
    async def health(response: Response) -> HealthResponse:
        response.headers.update(_no_store_headers())
        if shared is not None:
            await run_in_threadpool(shared.identity.database.ping)
        return HealthResponse(
            status="ok",
            profile_name=service_info.profile_name,
            embedding_profile=service_info.embedding_profile,
            rerank_profile=service_info.rerank_profile,
            rerank_enabled=service_info.rerank_enabled,
            max_concurrency=max_concurrency,
        )

    @app.get("/readyz")
    async def ready() -> JSONResponse:
        if shared is not None:
            try:
                await run_in_threadpool(shared.identity.database.ping)
                if shared.readiness is not None:
                    await run_in_threadpool(shared.readiness)
            except Exception:
                return _error(
                    503, "dependency_unavailable", "Service dependencies are unavailable."
                )
        return JSONResponse({"status": "ready"}, headers=_no_store_headers())

    @app.post(
        "/api/search",
        response_model=SearchResponse,
        responses={
            422: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    async def search(
        payload: SearchRequest,
        response: Response,
        request: Request,
    ) -> SearchResponse | JSONResponse:
        response.headers.update(_no_store_headers())
        library, guard = await scope(request, payload.library_id)
        limit = library.retriever.settings.output_limit if library else output_limit
        top_k = payload.top_k or limit
        if top_k > limit:
            span = recorder.start_span()
            span.end(status_code=422, outcome="invalid_top_k")
            return _error(
                422,
                "invalid_top_k",
                f"top_k must be between 1 and {limit}.",
            )
        admission = app.state.admission
        if not admission.try_acquire():
            span = recorder.start_span()
            span.end(status_code=429, outcome="admission_rejected")
            return _error(429, "service_busy", "The service is at its concurrency limit.")
        span = recorder.start_span()
        try:
            try:
                result = await retrieve(payload.query, library, guard)
                selected_info = _default_info(library.retriever) if library else service_info
                output = _search_response(result, info=selected_info, top_k=top_k)
                if guard is not None:
                    await run_in_threadpool(guard)
                span.end(
                    status_code=200,
                    outcome="success",
                    candidate_count=len(result.fused_candidates),
                    output_count=len(output.passages),
                    stage_timings=_timing_values(result.timings),
                )
                return output
            except (AccessDenied, DatabaseError):
                raise
            except Exception:
                span.end(status_code=503, outcome="retrieval_failed")
                return _error(
                    503,
                    "retrieval_failed",
                    "Retrieval failed; try again later.",
                )
        finally:
            admission.release()

    async def run_ask(
        payload: SearchRequest,
        top_k: int,
        active_answerer: Answerer,
        library: LibraryRuntime | None,
        guard: Callable[[], None] | None,
        *,
        history: TurnHistory,
    ) -> AskResponse | JSONResponse:
        started = time.perf_counter()
        span = recorder.start_span()
        try:
            try:
                result = await retrieve(_follow_up_search(payload.query, history), library, guard)
                selected_info = _default_info(library.retriever) if library else service_info
                retrieval = _search_response(result, info=selected_info, top_k=top_k)
            except (AccessDenied, DatabaseError):
                raise
            except (Exception, SystemExit):
                span.end(status_code=503, outcome="retrieval_failed")
                return _error(503, "retrieval_failed", "Retrieval failed; try again later.")
            # M11 remains a retrieval-only span, not an end-to-end generation trace.
            span.end(
                status_code=200,
                outcome="success",
                candidate_count=len(result.fused_candidates),
                output_count=len(retrieval.passages),
                stage_timings=_timing_values(result.timings),
            )
            try:
                with access_control(guard):
                    outcome = await run_in_threadpool(
                        active_answerer.answer,
                        payload.query,
                        result.passages[:top_k],
                        history=history,
                    )
                if guard is not None:
                    await run_in_threadpool(guard)
                output = _ask_response(
                    outcome,
                    retrieval,
                    total_seconds=time.perf_counter() - started,
                )
            except (AccessDenied, DatabaseError):
                raise
            except (Exception, SystemExit):
                if guard is not None:
                    await run_in_threadpool(guard)
                return JSONResponse(
                    status_code=503,
                    content={
                        "code": "generation_failed",
                        "message": PUBLIC_MESSAGES["generation_failed"],
                        "retrieval": retrieval.model_dump(),
                    },
                    headers=_no_store_headers(),
                )
            if outcome.status in {"generation_failed", "generation_timeout", "invalid_answer"}:
                return JSONResponse(
                    status_code=503,
                    content=output.model_dump(),
                    headers=_no_store_headers(),
                )
            return output
        finally:
            app.state.admission.release()

    async def submit_ask(
        payload: SearchRequest,
        library: LibraryRuntime | None,
        guard: Callable[[], None] | None,
        history: TurnHistory = (),
    ) -> AskResponse | JSONResponse:
        if answerer is None:
            return _error(503, "generation_unavailable", "Answer generation is not enabled.")
        limit = library.retriever.settings.output_limit if library else output_limit
        top_k = payload.top_k or limit
        if top_k > limit:
            return _error(422, "invalid_top_k", f"top_k must be between 1 and {limit}.")
        if not app.state.admission.try_acquire():
            return _error(429, "service_busy", "The service is at its concurrency limit.")
        work = asyncio.create_task(
            run_ask(payload, top_k, answerer, library, guard, history=history)
        )
        pending_asks.add(work)
        work.add_done_callback(pending_asks.discard)
        return await asyncio.shield(work)

    @app.post("/api/ask", response_model=AskResponse)
    async def ask(
        payload: SearchRequest, response: Response, request: Request
    ) -> AskResponse | JSONResponse:
        response.headers.update(_no_store_headers())
        library, guard = await scope(request, payload.library_id)
        return await submit_ask(payload, library, guard)

    if shared is not None and quick_answers is not None:
        turns = quick_answers
        originals = shared.directory_ingestion is not None

        async def generate_quick_answer(
            payload: QuickAskRequest, request: Request, actor: Principal
        ) -> QuickAskResponse | JSONResponse:
            library, guard = await scope(request, payload.library_id)
            assert library is not None
            previous = payload.previous_turn_id
            history = (
                await run_in_threadpool(turns.history, actor, payload.library_id, previous)
                if previous is not None
                else ()
            )
            output = await submit_ask(payload, library, guard, history)
            if isinstance(output, JSONResponse):
                return output
            turn_id = uuid.uuid4()
            result, refs = _quick_result(output, turn_id, library, originals=originals)
            await run_in_threadpool(
                turns.save,
                actor,
                payload.library_id,
                question=payload.query,
                previous_turn_id=previous,
                turn_id=turn_id,
                request_id=payload.request_id,
                top_k=payload.top_k,
                result=result.model_dump(mode="json"),
                refs=refs,
            )
            return result

        async def run_quick_answer(
            payload: QuickAskRequest, request: Request, actor: Principal
        ) -> QuickAskResponse | JSONResponse:
            if payload.request_id is None:
                return await generate_quick_answer(payload, request, actor)
            lock_key = f"quick-answer:{actor.id}:{payload.request_id}"
            async with contextmanager_in_threadpool(
                turns.database.try_advisory_lock(lock_key)
            ) as acquired:
                saved = await run_in_threadpool(
                    turns.replay,
                    actor,
                    payload.library_id,
                    payload.request_id,
                    question=payload.query,
                    previous_turn_id=payload.previous_turn_id,
                    top_k=payload.top_k,
                )
                if saved is not None:
                    return QuickAskResponse.model_validate(saved)
                if not acquired:
                    return _error(409, "quick_answer_in_progress", "This answer is still running.")
                return await generate_quick_answer(payload, request, actor)

        pending_quick_answers: set[asyncio.Task[QuickAskResponse | JSONResponse]] = set()

        @app.post("/api/quick-answers", response_model=QuickAskResponse)
        async def quick_ask(
            payload: QuickAskRequest, request: Request
        ) -> QuickAskResponse | JSONResponse:
            work = asyncio.create_task(run_quick_answer(payload, request, principal(request)))
            pending_quick_answers.add(work)
            work.add_done_callback(pending_quick_answers.discard)
            return await asyncio.shield(work)

    async def run_investigation(
        payload: InvestigateRequest,
        active_agent: DocumentAgent,
        stop: threading.Event,
        *,
        observe: Callable[[AgentProgress], None] | None = None,
        model: str | None = None,
        guard: Callable[[], None] | None = None,
    ) -> JSONResponse:
        decisions: dict[int, AgentProgress] = {}

        def record_progress(event: AgentProgress) -> None:
            if event.action == "decide" and event.phase == "completed":
                decisions[event.step] = event
            if observe is not None:
                observe(event)

        try:
            with access_control(guard):
                outcome = await run_in_threadpool(
                    active_agent.run, payload.query, cancelled=stop.is_set, observe=record_progress
                )
            events = []
            for event in outcome.events:
                row = asdict(event)
                decision = decisions.get(event.step) if event.action == "decide" else None
                if decision is not None:
                    row["outcome"] = decision.outcome
                    if decision.decision is not None:
                        row["decision"] = asdict(decision.decision)
                events.append(row)
            content = {
                "status": outcome.status,
                "message": AGENT_MESSAGES[outcome.status],
                "blocks": [asdict(block) for block in outcome.blocks],
                "sources": [
                    AnswerSourceResponse(
                        citation_id=row.citation_id,
                        rank=row.ranked.rank,
                        title=row.title,
                        text=row.ranked.passage.text,
                        source_url=safe_source_url(row.ranked.passage.metadata.get("source_url")),
                    ).model_dump()
                    for row in outcome.evidence
                ],
                "clarification": outcome.clarification,
                **outcome.preview_fields(),
                "events": events,
                "usage": {
                    "model_calls": outcome.model_calls,
                    "search_calls": outcome.search_calls,
                    "read_calls": outcome.read_calls,
                    "prompt_estimated_tokens": outcome.prompt_estimated_tokens,
                },
                "total_seconds": outcome.total_seconds,
                "agent_profile": outcome.profile_fingerprint,
                "model": model,
            }
            failed = outcome.status in {
                "invalid_action",
                "invalid_answer",
                "generation_failed",
                "generation_timeout",
                "retrieval_failed",
            }
            return JSONResponse(
                content=content,
                status_code=503 if failed else 200,
                headers=_no_store_headers(),
            )
        except (Exception, SystemExit):
            return _error(503, "agent_failed", "Document investigation failed.")
        finally:
            app.state.admission.release()

    async def legacy_setup(
        payload: InvestigateRequest,
        request: Request,
    ) -> tuple[DocumentAgent | None, str | None, Callable[[], None] | None, JSONResponse | None]:
        guard: Callable[[], None] | None
        if shared is not None and payload.library_id is None:
            from zhrag.service.investigation_scope import (  # noqa: PLC0415
                all_library_profile,
                select_all,
            )

            actor = principal(request)
            libraries = await run_in_threadpool(select_all, shared, actor)
            choices = all_library_profile(libraries).models
            default = next(iter(choices), None)

            def authorize_all() -> None:
                for key in sorted(libraries):
                    shared.identity.authorize(actor, key)

            guard = authorize_all
            default_agent = choices.get(default or "")
        else:
            library, guard = await scope(request, payload.library_id)
            choices = library.models if library else models
            default = library.default_model if library else default_model
            default_agent = agent if library is None else choices.get(default or "")
        model = payload.model or default
        if default_agent is None:
            return (
                None,
                None,
                None,
                _error(503, "agent_unavailable", "Document investigation is not enabled."),
            )
        active = choices.get(payload.model) if payload.model is not None else default_agent
        if active is None:
            return (
                None,
                None,
                None,
                _error(422, "invalid_model", "The selected model is not available."),
            )
        if payload.generation_provider is not None:
            provider = generators.get(model or "", {}).get(payload.generation_provider)
            if provider is None:
                return (
                    None,
                    None,
                    None,
                    _error(
                        422,
                        "invalid_generation_provider",
                        "The selected model provider is unavailable.",
                    ),
                )
            active = provider.configure(active)
        if payload.retrieval_provider is not None:
            configure = providers.get(payload.retrieval_provider)
            if configure is None:
                return (
                    None,
                    None,
                    None,
                    _error(
                        422, "invalid_retrieval_provider", "The selected provider is not available."
                    ),
                )
            active = configure(active)
        if not app.state.admission.try_acquire():
            return (
                None,
                None,
                None,
                _error(429, "service_busy", "The service is at its concurrency limit."),
            )
        return active, model, guard, None

    async def audit_legacy(
        request: Request,
        library_id: str | None,
        response: JSONResponse,
        run_id: str,
    ) -> None:
        if shared is not None:
            actor = principal(request)
            event = AuditEvent(
                "investigation.legacy",
                "investigation",
                correlation(request),
                run_id,
                actor.id,
                result="success" if response.status_code < 400 else "failed",
                library_id=library_id,
            )
            await run_in_threadpool(shared.identity.record, event)

    @app.post("/api/investigate", response_model=None)
    async def investigate(payload: InvestigateRequest, request: Request) -> JSONResponse:
        active, model, guard, error = await legacy_setup(payload, request)
        if error is not None:
            return error
        assert active is not None
        stop = threading.Event()
        work = asyncio.create_task(
            run_investigation(payload, active, stop, model=model, guard=guard)
        )
        pending_investigations.add(work)
        work.add_done_callback(pending_investigations.discard)
        try:
            while not work.done():
                await asyncio.wait({work}, timeout=0.1)
                if await request.is_disconnected():
                    stop.set()
            response = await asyncio.shield(work)
            if guard is not None:
                await run_in_threadpool(guard)
            await audit_legacy(request, payload.library_id, response, uuid.uuid4().hex)
            return response
        except asyncio.CancelledError:
            stop.set()
            raise

    @app.post("/api/investigate/stream", response_model=None)
    async def investigate_stream(
        payload: InvestigateRequest,
        request: Request,
    ) -> StreamingResponse | JSONResponse:
        active, model, guard, error = await legacy_setup(payload, request)
        if error is not None:
            return error
        assert active is not None
        feed = ProgressFeed()
        work = asyncio.create_task(
            run_investigation(
                payload, active, feed.stop, observe=feed.observe, model=model, guard=guard
            )
        )
        pending_investigations.add(work)
        work.add_done_callback(pending_investigations.discard)

        async def complete(response: JSONResponse) -> None:
            await audit_legacy(request, payload.library_id, response, feed.run_id)

        return feed.response(
            work,
            guard=guard,
            complete=complete,
            denied=lambda exc: app.state.log_denial(request, exc),
        )

    # Optional compiled React client. The original root page and API contracts stay available.
    workbench_dir = frontend_dir or Path(__file__).resolve().parents[3] / "frontend" / "dist"
    workbench_index = workbench_dir / "index.html"
    if workbench_index.is_file():
        if shared is not None:
            markup = read_text(workbench_index).replace(
                "</head>", '<meta name="zhrag-mode" content="shared"></head>', 1
            )

            @app.get("/workbench/", include_in_schema=False)
            @app.get("/workbench/index.html", include_in_schema=False)
            async def shared_workbench() -> HTMLResponse:
                return HTMLResponse(markup, headers=_no_store_headers())

        app.mount("/workbench", StaticFiles(directory=workbench_dir, html=True), name="workbench")

    return app
