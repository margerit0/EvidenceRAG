"""Search authorized releases and synthesize answers from a previously returned hit list."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from typing import Annotated, Protocol
from uuid import UUID, uuid4

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from psycopg import Error as DatabaseError
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from zhrag.access_control import access_control
from zhrag.answering import PUBLIC_MESSAGES, Answerer, AnswerStatus
from zhrag.identity import AccessDenied, Principal, require_library, require_session
from zhrag.retrieval.online import RankedPassage
from zhrag.service.access import LibraryRuntime, SharedService, principal
from zhrag.service.document_view import document_view, original_response, safe_source_url
from zhrag.store.base import Passage

MAX_LIBRARIES = 6
MAX_HITS = 20
EXCERPT_LIMIT = 4_000
API_PATH = "/api/cross-library-searches"


class CrossLibraryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: Annotated[str, Field(min_length=1, max_length=2_000, pattern=r"^[^\x00]+$")]
    library_ids: Annotated[
        list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]],
        Field(min_length=1, max_length=MAX_LIBRARIES),
    ]


class SearchLibrary(BaseModel):
    name: str
    snapshot: str
    release: str | None


class HitRef(BaseModel):
    library_id: str
    doc_id: str
    fused_rank: int
    rerank_score: float


class SearchSnapshot(BaseModel):
    query: str
    libraries: dict[str, SearchLibrary]
    hits: list[HitRef]


class SearchHit(BaseModel):
    id: int
    library_id: str
    library_name: str
    library_release: str | None
    title: str
    path: str | None
    text: str
    text_truncated: bool


class HitDetail(SearchHit):
    source_url: str | None
    original_url: str | None


class CrossLibraryResults(BaseModel):
    search_id: UUID
    hits: list[SearchHit]
    unpublished_library_ids: list[str]


class SynthesisBlock(BaseModel):
    text: str
    citations: list[int]


class Synthesis(BaseModel):
    status: AnswerStatus
    message: str
    blocks: list[SynthesisBlock]


class Admission(Protocol):
    def try_acquire(self) -> bool: ...

    def release(self) -> None: ...


@contextmanager
def _admitted(admission: Admission, failure_code: str) -> Iterator[None]:
    if not admission.try_acquire():
        raise HTTPException(429, detail={"code": "service_busy"})
    try:
        yield
    except (HTTPException, AccessDenied, DatabaseError):
        raise
    except (Exception, SystemExit) as exc:
        raise HTTPException(503, detail={"code": failure_code}) from exc
    finally:
        admission.release()


def _hit(
    hit_id: int,
    library_id: str,
    library: SearchLibrary,
    passage: Passage,
    *,
    full: bool = False,
) -> SearchHit:
    path = passage.metadata.get("path")
    heading = passage.metadata.get("heading_path")
    text = passage.text if full else passage.text[:EXCERPT_LIMIT]
    title = heading if isinstance(heading, str) and heading else path
    return SearchHit(
        id=hit_id,
        library_id=library_id,
        library_name=library.name,
        library_release=library.release,
        title=title if isinstance(title, str) and title else "未命名文档",
        path=path if isinstance(path, str) and path else None,
        text=text,
        text_truncated=len(passage.text) != len(text),
    )


def _rank_hits(
    per_library: dict[str, tuple[RankedPassage, ...]], runtimes: dict[str, LibraryRuntime]
) -> list[tuple[str, RankedPassage]]:
    profiles = {
        (runtime.retriever.settings.rerank_enabled, runtime.retriever.settings.rerank_profile)
        for runtime in runtimes.values()
    }
    compare_scores = len(profiles) == 1 and next(iter(profiles))[0]
    candidates = [(library_id, row) for library_id, rows in per_library.items() for row in rows]
    candidates.sort(
        key=lambda hit: (
            -hit[1].rerank_score if compare_scores else 0,
            hit[1].rank,
            hit[0],
        )
    )
    # Keep one result per matching library if its best hit fell below the display limit.
    best: dict[str, tuple[str, RankedPassage]] = {}
    for candidate in candidates:
        best.setdefault(candidate[0], candidate)
    remaining = MAX_HITS - len(best)
    selected = []
    for candidate in candidates:
        if candidate is best[candidate[0]]:
            selected.append(candidate)
        elif remaining:
            selected.append(candidate)
            remaining -= 1
    return selected


class CrossLibrarySearches:
    def __init__(self, shared: SharedService):
        self.shared = shared
        self.identity = shared.identity
        self.database = self.identity.database

    def search(self, actor: Principal, payload: CrossLibraryRequest) -> CrossLibraryResults:
        library_ids = sorted(payload.library_ids)
        if len(set(library_ids)) != len(library_ids):
            raise HTTPException(422, detail={"code": "duplicate_library"})
        self.identity.authorize_libraries(actor, library_ids)
        names = {row["id"]: row["name"] for row in self.identity.visible_libraries(actor)}
        libraries: dict[str, SearchLibrary] = {}
        runtimes: dict[str, LibraryRuntime] = {}
        unpublished = []
        for library_id in library_ids:
            if library_id not in names:
                raise AccessDenied("library", library_id, library_id=library_id)
            runtime = self.shared.select(actor, library_id, allow_unpublished=True)
            if self.shared.current_runtime and runtime.version is None:
                unpublished.append(library_id)
                continue
            runtimes[library_id] = runtime
            libraries[library_id] = SearchLibrary(
                name=names[library_id], snapshot=runtime.snapshot, release=runtime.version
            )
        per_library = {}
        for library_id, runtime in runtimes.items():
            with access_control(partial(self.identity.authorize, actor, library_id)):
                per_library[library_id] = runtime.retriever.retrieve(payload.query).passages

        search_id = uuid4()
        refs = []
        hits = []
        for hit_id, (library_id, row) in enumerate(_rank_hits(per_library, runtimes), 1):
            refs.append(
                HitRef(
                    library_id=library_id,
                    doc_id=row.passage.doc_id,
                    fused_rank=row.fused_rank,
                    rerank_score=row.rerank_score,
                )
            )
            hits.append(_hit(hit_id, library_id, libraries[library_id], row.passage))
        with self.database.transaction() as db:
            require_session(db, actor)
            for library_id in library_ids:
                require_library(db, actor.id, library_id)
            db.execute(
                "INSERT INTO cross_library_searches (id,created_by,query,libraries,hits) "
                "VALUES (%s,%s,%s,%s,%s)",
                (
                    search_id,
                    actor.id,
                    payload.query,
                    Jsonb({key: value.model_dump() for key, value in libraries.items()}),
                    Jsonb([ref.model_dump() for ref in refs]),
                ),
            )
        return CrossLibraryResults(
            search_id=search_id, hits=hits, unpublished_library_ids=unpublished
        )

    def snapshot(self, actor: Principal, search_id: UUID) -> SearchSnapshot:
        with self.database.transaction() as db:
            require_session(db, actor)
            row = db.execute(
                "SELECT query,libraries,hits FROM cross_library_searches "
                "WHERE id=%s AND created_by=%s",
                (search_id, actor.id),
            ).fetchone()
        if row is None:
            raise HTTPException(404, detail={"code": "search_not_found"})
        return SearchSnapshot.model_validate(row)

    def passages(
        self, actor: Principal, library_id: str, library: SearchLibrary, doc_ids: list[str]
    ) -> dict[str, Passage]:
        self.identity.authorize(actor, library_id)
        if library_id not in self.shared.libraries:
            raise AccessDenied("library", library_id, library_id=library_id)
        historical = self.shared.historical_runtime
        runtime = (
            historical(library_id, library.release, library.snapshot)
            if historical
            else self.shared.select(actor, library_id)
        )
        if (runtime.version, runtime.snapshot) != (library.release, library.snapshot):
            raise HTTPException(409, detail={"code": "search_snapshot_unavailable"})
        self.identity.authorize(actor, library_id)
        rows = runtime.retriever.store.fetch(doc_ids)
        by_id = {row.doc_id: row for row in rows}
        if len(rows) != len(doc_ids) or by_id.keys() != set(doc_ids):
            raise HTTPException(409, detail={"code": "search_snapshot_unavailable"})
        return by_id

    def hit(
        self, actor: Principal, search_id: UUID, hit_id: int
    ) -> tuple[HitRef, SearchLibrary, Passage]:
        snapshot = self.snapshot(actor, search_id)
        if not 1 <= hit_id <= len(snapshot.hits):
            raise HTTPException(404, detail={"code": "hit_not_found"})
        ref = snapshot.hits[hit_id - 1]
        library = snapshot.libraries[ref.library_id]
        passage = self.passages(actor, ref.library_id, library, [ref.doc_id])[ref.doc_id]
        return ref, library, passage

    def answer(self, actor: Principal, search_id: UUID, answerer: Answerer) -> Synthesis:
        snapshot = self.snapshot(actor, search_id)

        def guard() -> None:
            self.identity.authorize_libraries(actor, snapshot.libraries)

        guard()
        by_library: dict[str, list[str]] = {}
        for hit in snapshot.hits:
            by_library.setdefault(hit.library_id, []).append(hit.doc_id)
        passages = {
            key: self.passages(actor, key, snapshot.libraries[key], doc_ids)
            for key, doc_ids in by_library.items()
        }
        sources = {}
        ranked = []
        for hit_id, hit in enumerate(snapshot.hits, 1):
            sources[hit_id] = (hit.library_id, snapshot.libraries[hit.library_id].name)
            ranked.append(
                RankedPassage(
                    hit_id, hit.fused_rank, hit.rerank_score, passages[hit.library_id][hit.doc_id]
                )
            )
        # Give each matching library a chance to contribute within the shared context budget.
        first = set()
        preferred: list[RankedPassage] = []
        rest: list[RankedPassage] = []
        for row in ranked:
            library_id = sources[row.rank][0]
            (rest if library_id in first else preferred).append(row)
            first.add(library_id)
        with access_control(guard):
            outcome = answerer.answer(snapshot.query, [*preferred, *rest], libraries=sources)
        guard()
        if outcome.status in {"generation_failed", "generation_timeout", "invalid_answer"}:
            raise HTTPException(503, detail={"code": outcome.status})
        citation_hits = {item.citation_id: item.ranked.rank for item in outcome.context.evidence}
        return Synthesis(
            status=outcome.status,
            message=PUBLIC_MESSAGES[outcome.status],
            blocks=[
                SynthesisBlock(text=b.text, citations=[citation_hits[c] for c in b.citations])
                for b in outcome.blocks
            ],
        )


def install_cross_library(
    app: FastAPI, shared: SharedService, answerer: Answerer | None, admission: Admission
) -> None:
    router = APIRouter(prefix=API_PATH)
    searches = CrossLibrarySearches(shared)

    @router.post("")
    def search(payload: CrossLibraryRequest, request: Request) -> CrossLibraryResults:
        with _admitted(admission, "retrieval_failed"):
            return searches.search(principal(request), payload)

    @router.post("/{search_id}/answer")
    def answer(search_id: UUID, request: Request) -> Synthesis:
        if answerer is None:
            raise HTTPException(503, detail={"code": "generation_unavailable"})
        with _admitted(admission, "generation_failed"):
            return searches.answer(principal(request), search_id, answerer)

    @router.get("/{search_id}/hits/{hit_id}")
    def hit(search_id: UUID, hit_id: int, request: Request) -> HitDetail:
        actor = principal(request)
        with _admitted(admission, "hit_unavailable"):
            ref, library, passage = searches.hit(actor, search_id, hit_id)
            original_url = None
            if (
                shared.directory_ingestion
                and library.release
                and passage.source_key.startswith("directory-")
            ):
                original_url = f"{API_PATH}/{search_id}/hits/{hit_id}/document"
            result = HitDetail(
                **_hit(hit_id, ref.library_id, library, passage, full=True).model_dump(),
                source_url=safe_source_url(passage.metadata.get("source_url")),
                original_url=original_url,
            )
            shared.identity.authorize(actor, ref.library_id)
            return result

    @router.get("/{search_id}/hits/{hit_id}/document")
    @router.get("/{search_id}/hits/{hit_id}/original")
    def original(search_id: UUID, hit_id: int, request: Request, inline: bool = False) -> Response:
        actor = principal(request)
        with _admitted(admission, "hit_unavailable"):
            ref, library, passage = searches.hit(actor, search_id, hit_id)
            directories = shared.directory_ingestion
            if not directories or library.release is None:
                raise HTTPException(404, detail={"code": "original_not_found"})
            row = directories.cited_file(
                ref.library_id, library.release, passage.source_key, passage.doc_id
            )
            if row is None:
                raise HTTPException(404, detail={"code": "original_not_found"})
            response: Response
            if request.url.path.endswith("/document"):
                response = document_view(
                    row,
                    "./original",
                    release=library.release,
                    chunk=passage.doc_id,
                    excerpt=passage.text,
                )
            else:
                response = original_response(
                    row["path"], directories.read_original(row), inline=inline
                )
            shared.identity.authorize(actor, ref.library_id)
            return response

    app.include_router(router)
