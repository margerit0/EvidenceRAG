"""Review reported answers and stage corrections through controlled library releases."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.identity import Principal, require_library, require_session
from zhrag.library_imports import (
    FeedbackRevision,
    ImportDraft,
    ImportedFile,
    ImportErrorResponse,
    LibraryImports,
    ParseCorrection,
)
from zhrag.postgres import DatabaseSession
from zhrag.service.access import principal
from zhrag.service.document_view import document_view, original_response
from zhrag.service.library_imports import Generation, Version, _body

type CorrectionText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]
type CitationID = Annotated[int, Field(strict=True, gt=0)]


class ReviewedFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback_at: AwareDatetime
    base_generation: Generation


class ParseInput(ReviewedFeedback):
    action: Literal["parse"]
    citation_id: CitationID
    text: CorrectionText


class FAQInput(ReviewedFeedback):
    action: Literal["faq"]
    citation_id: CitationID
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    text: CorrectionText


class PrepareCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    change: Annotated[ParseInput | FAQInput, Field(discriminator="action")]


def install_knowledge_corrections(  # noqa: PLR0915
    app: FastAPI,
    imports: LibraryImports,
    directories: DirectoryIngestion | None,
    check_library: Callable[[str], None],
    prepare_draft: Callable[
        [Request, Principal, str, str, Callable[[], ImportDraft]], Awaitable[dict[str, Any]]
    ],
) -> None:
    router = APIRouter(prefix="/api/admin/imports/{library}/corrections")

    @contextmanager
    def authorized(actor: Principal, library: str) -> Iterator[DatabaseSession]:
        with imports.registry.database.transaction() as db:
            require_session(db, actor, admin=True)
            check_library(library)
            require_library(db, actor.id, library)
            yield db

    def authorize(actor: Principal, library: str) -> None:
        with authorized(actor, library):
            pass

    def report(actor: Principal, library: str, turn: UUID) -> dict[str, Any]:
        with authorized(actor, library) as db:
            row = db.execute(
                """SELECT question, result, document_refs, feedback, feedback_at,
                correction_action, correction_version, corrected_at
                FROM quick_answer_turns WHERE library_id=%s AND id=%s AND feedback IS NOT NULL""",
                (library, turn),
            ).fetchone()
        if row is None:
            raise ImportErrorResponse("feedback_not_found", 404)
        return row

    def source_for(row: dict[str, Any], citation_id: int) -> dict[str, Any]:
        for source in row["result"]["sources"]:
            if source["citation_id"] == citation_id:
                return dict(source)
        raise ImportErrorResponse("citation_not_found", 404)

    def original_for(
        library: str, version: str | None, ref: list[str] | None
    ) -> dict[str, Any] | None:
        if (
            directories is None
            or version is None
            or ref is None
            or not ref[0].startswith("directory-")
        ):
            return None
        return directories.cited_file(library, version, *ref)

    def editable_block(
        library: str, version: str | None, ref: list[str] | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        original = original_for(library, version, ref)
        result = original and original["parsed_result"]
        position = result.get("positions", {}).get(ref[1]) if ref and result else None
        if original is None or not result or position is None:
            raise ImportErrorResponse("correction_block_unavailable", 409)
        block = result["blocks"][position]
        if not block.get("indexed", True):
            raise ImportErrorResponse("correction_block_unavailable", 409)
        return original, block

    def current_documents(library: str, version: str | None) -> Mapping[str, Mapping[str, object]]:
        return imports.registry.get(library, version).artifacts()[0].documents if version else {}

    def matches(documents: Mapping[str, Mapping[str, object]], ref: list[str] | None) -> bool:
        ids = documents.get(ref[0], {}).get("chunk_ids") if ref else None
        return ref is not None and isinstance(ids, list) and ref[1] in ids

    @router.get("")
    def queue(
        request: Request,
        library: str,
        handled: bool = False,
        offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    ) -> dict[str, Any]:
        actor = principal(request)
        with authorized(actor, library) as db:
            rows = db.execute(
                """SELECT id, left(question, 180) AS question, feedback, feedback_at,
                correction_version FROM quick_answer_turns
                WHERE library_id=%s AND feedback IS NOT NULL AND (corrected_at IS NOT NULL)=%s
                ORDER BY feedback_at DESC, id LIMIT 21 OFFSET %s""",
                (library, handled, offset),
            ).fetchall()
        return {"items": rows[:20], "has_more": len(rows) > 20}

    @router.get("/{turn}")
    def detail(request: Request, library: str, turn: UUID) -> dict[str, Any]:
        actor = principal(request)
        row = report(actor, library, turn)
        result = row.pop("result")
        refs = row.pop("document_refs")
        current = imports.registry.active(library)
        documents = current_documents(library, current.version)
        sources = []
        for source in result["sources"]:
            citation_id = source["citation_id"]
            ref = refs.get(str(citation_id))
            version_matches = matches(documents, ref)
            has_original = bool(
                directories
                and result["library_release"]
                and ref
                and ref[0].startswith("directory-")
            )
            sources.append(
                {
                    **source,
                    "original_url": str(
                        request.url_for(
                            "correction_document",
                            library=library,
                            turn=turn,
                            citation_id=citation_id,
                        ).path
                    )
                    if has_original
                    else None,
                    "current": version_matches,
                    "can_ground_faq": version_matches
                    and bool(ref and not ref[0].startswith("faq:")),
                    "can_edit": has_original and version_matches,
                }
            )
        authorize(actor, library)
        return {
            **row,
            "id": turn,
            "blocks": result["blocks"],
            "sources": sources,
            "library_release": result["library_release"],
            "library_snapshot": result["library_snapshot"],
            "current": asdict(current),
        }

    @router.get("/{turn}/citations/{citation_id}/block")
    def current_block(
        request: Request, library: str, turn: UUID, citation_id: int
    ) -> dict[str, Any]:
        actor = principal(request)
        row = report(actor, library, turn)
        source_for(row, citation_id)
        current = imports.registry.active(library)
        _, block = editable_block(
            library, current.version, row["document_refs"].get(str(citation_id))
        )
        authorize(actor, library)
        return {"label": block["label"], "text": block["text"], "generation": current.generation}

    @router.get("/{turn}/citations/{citation_id}/document", name="correction_document")
    @router.get("/{turn}/citations/{citation_id}/original")
    def historical_original(
        request: Request, library: str, turn: UUID, citation_id: int, inline: bool = False
    ) -> Response:
        actor = principal(request)
        row = report(actor, library, turn)
        source = source_for(row, citation_id)
        ref = row["document_refs"].get(str(citation_id))
        version = row["result"]["library_release"]
        original = original_for(library, version, ref)
        if original is None or ref is None or directories is None:
            raise ImportErrorResponse("original_not_found", 404)
        response = (
            original_response(original["path"], directories.read_original(original), inline=inline)
            if request.url.path.endswith("/original")
            else document_view(
                original, "./original", release=version, chunk=ref[1], excerpt=source["text"]
            )
        )
        authorize(actor, library)
        return response

    @router.post("/{turn}/source", status_code=204)
    def finish_source(
        request: Request, library: str, turn: UUID, body: ReviewedFeedback
    ) -> Response:
        actor = principal(request)
        feedback = FeedbackRevision(turn, body.feedback_at)
        with authorized(actor, library) as db:
            current = imports.registry._state(db, library)
            if current.generation != body.base_generation:
                raise ImportErrorResponse("stale_library_release", 409)
            row = feedback.require_pending(db, library)
            if current.version is None or current.version == row["result"]["library_release"]:
                raise ImportErrorResponse("correction_release_required", 409)
            feedback.finish(db, library, actor, "source", current.version)
        return Response(status_code=204)

    @router.post("/{turn}/drafts/{version}", status_code=201)
    async def prepare(
        request: Request, library: str, turn: UUID, version: Version
    ) -> dict[str, Any]:
        actor = principal(request)
        await run_in_threadpool(authorize, actor, library)
        body = (await _body(request, PrepareCorrection, "invalid_correction", limit=32_768)).change

        def operation() -> ImportDraft:
            row = report(actor, library, turn)
            current = imports.registry.active(library)
            if current.generation != body.base_generation:
                raise ImportErrorResponse("stale_library_release", 409)
            source = source_for(row, body.citation_id)
            ref = row["document_refs"].get(str(body.citation_id))
            if ref is None or not matches(current_documents(library, current.version), ref):
                raise ImportErrorResponse("correction_citation_changed", 409)
            change: ImportedFile | ParseCorrection
            if isinstance(body, ParseInput):
                original, block = editable_block(library, current.version, ref)
                change = DirectoryIngestion.correct_block(original, ref[1], body.text)
                before, after = block["text"], body.text
            else:
                if ref[0].startswith("faq:"):
                    raise ImportErrorResponse("correction_citation_changed", 409)
                quote = "\n".join(f"> {line}" for line in source["text"].splitlines())
                after = (
                    f"# {body.question}\n\n{body.text}\n\n## 依据\n\n{source['title']}\n\n{quote}"
                )
                before = source["text"]
                change = ImportedFile(f"faq-{turn}.md", after)
            return imports.prepare_correction(
                actor,
                library,
                version,
                body.base_generation,
                FeedbackRevision(turn, body.feedback_at),
                citation_id=body.citation_id,
                citation_ref=(ref[0], ref[1]),
                before=before,
                after=after,
                change=change,
            )

        return await prepare_draft(request, actor, library, version, operation)

    app.include_router(router)
