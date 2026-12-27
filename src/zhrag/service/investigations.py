"""Durable investigation routes. Subscription cancellation never owns a worker."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Annotated, Any

from fastapi import APIRouter, FastAPI, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from zhrag.agent import AgentOutcome, _Run
from zhrag.agent_checkpoint import unpack
from zhrag.identity import AccessDenied, Principal
from zhrag.investigation_executor import (
    InvestigationExecutor,
    InvestigationProfile,
    outcome_response,
)
from zhrag.investigation_store import RunConflict
from zhrag.service.access import SharedService, correlation, principal
from zhrag.service.document_view import document_view, original_response
from zhrag.service.investigation_scope import PREFIX, all_library_profile, select_all


class CreateRun(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: Annotated[str, Field(min_length=8, max_length=128)]
    query: Annotated[str, Field(min_length=1, max_length=2000)]
    model: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    library_id: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    source_key: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    retrieval_provider: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    generation_provider: Annotated[str, Field(min_length=1, max_length=64)] | None = None


class RunCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: Annotated[str, Field(min_length=8, max_length=128)]
    version: Annotated[int, Field(strict=True, ge=1)]
    wait_id: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    text: (
        Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, max_length=2000)]
        | None
    ) = None

    def validate_action(self, action: str) -> None:
        if action not in {"pause", "resume", "cancel", "supplement"}:
            raise RunConflict("unknown_operation", 404)
        if action != "supplement" and (self.wait_id is not None or self.text is not None):
            raise RunConflict("unexpected_supplement", 422)


def public_run(
    executor: InvestigationExecutor,
    run_id: str,
    *,
    actor: Principal | None = None,
    audit_id: str | None = None,
) -> dict[str, Any]:
    row, events, attempts = executor.store.snapshot(run_id, actor=actor, audit_id=audit_id)
    return _run_response(run_id, row, events, attempts)


def _run_response(
    run_id: str,
    row: dict[str, Any],
    events: list[dict[str, Any]],
    attempts: list[dict[str, Any]],
) -> dict[str, Any]:
    state: _Run = unpack(row["checkpoint"]["state"])
    progress = [
        {**item["payload"], "seq": item["seq"], "run_id": run_id}
        for item in events
        if item["kind"] == "progress"
    ]
    response = row["response"] or outcome_response(
        AgentOutcome(
            "cancelled" if row["status"] == "cancelled" else "clarification_needed",
            (),
            tuple(state.evidence.values()),
            row["clarification"],
            tuple(state.events),
            state.model_calls,
            state.search_calls,
            state.read_calls,
            state.prompt_tokens,
            row["active_seconds"],
            row["profile"],
        ),
        row["model"],
    )
    response["total_seconds"] = row["active_seconds"]
    return {
        "schema_version": row["schema_version"],
        "run_id": run_id,
        "library_id": row["library_id"],
        "all_libraries": row["snapshot"].startswith(PREFIX),
        "library_release": row["library_release"],
        "created_by": row["created_by"],
        "query": row["query"],
        "source_key": state.source_key,
        "model": row["model"],
        "generation_model_name": row["settings"].get("generation_model_name"),
        "status": row["status"],
        "reason": row["reason"],
        "version": row["version"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "active_seconds": row["active_seconds"],
        "settings": row["settings"],
        "wait_id": row["wait_id"],
        "clarification": row["clarification"],
        "supplements": row["supplements"],
        "response": response,
        "progress": progress,
        "cursor": row["next_seq"] - 1,
        "boundary": row["checkpoint"]["phase"],
        "checkpoint_revision": row["checkpoint_revision"],
        "attempts": attempts,
    }


def _install_citations(
    router: APIRouter, executor: InvestigationExecutor, shared: SharedService
) -> None:
    def citation_details(
        run_id: str, citation_id: int, request: Request
    ) -> tuple[dict[str, Any], str | None, dict[str, Any] | None, str | None]:
        actor = principal(request)
        saved, events, attempts = executor.store.snapshot(
            run_id, actor=actor, audit_id=correlation(request)
        )
        row = _run_response(run_id, saved, events, attempts)
        source = next(
            (item for item in row["response"]["sources"] if item["citation_id"] == citation_id),
            None,
        )
        if source is None:
            raise RunConflict("citation_not_found", 404)
        release = row["library_release"]
        directories = shared.directory_ingestion
        if directories is None:
            return dict(source), None, None, None
        state: _Run = unpack(saved["checkpoint"]["state"])
        evidence = next(
            (item for item in state.evidence.values() if item.citation_id == citation_id), None
        )
        if evidence is None or not evidence.ranked.passage.source_key.startswith("directory-"):
            return dict(source), None, None, None
        passage = evidence.ranked.passage
        library_id = str(passage.metadata.get("investigation_library_id") or row["library_id"])
        release = passage.metadata.get("investigation_library_release") or release
        chunk_id = str(passage.metadata.get("investigation_doc_id") or passage.doc_id)
        if not isinstance(release, str):
            return dict(source), None, None, None
        original = directories.cited_file(library_id, release, passage.source_key, chunk_id)
        return dict(source), release, original, chunk_id

    @router.get("/{run_id}/citations/{citation_id}")
    def citation(run_id: str, citation_id: int, request: Request) -> dict[str, Any]:
        source, _, row, _ = citation_details(run_id, citation_id, request)
        if row is not None:
            source["original_available"] = True
        return source

    @router.get("/{run_id}/citations/{citation_id}/document")
    def citation_document(run_id: str, citation_id: int, request: Request) -> Response:
        source, release, row, chunk = citation_details(run_id, citation_id, request)
        if row is None:
            raise RunConflict("original_not_found", 404)
        return document_view(
            row, "./original", release=release, chunk=chunk, excerpt=source["text"]
        )

    @router.get("/{run_id}/citations/{citation_id}/original")
    def citation_original(
        run_id: str, citation_id: int, request: Request, inline: bool = False
    ) -> Response:
        _, _, row, _ = citation_details(run_id, citation_id, request)
        directories = shared.directory_ingestion
        if row is None or directories is None:
            raise RunConflict("original_not_found", 404)
        return original_response(row["path"], directories.read_original(row), inline=inline)


def install_investigations(
    app: FastAPI,
    executor: InvestigationExecutor,
    shared: SharedService,
) -> None:
    router = APIRouter(prefix="/api/investigations")
    store = executor.store

    @app.exception_handler(RunConflict)
    async def conflict(_request: Request, exc: RunConflict) -> JSONResponse:
        return JSONResponse({"code": exc.code, "message": exc.code}, status_code=exc.status)

    @router.post("", status_code=201)
    def create(payload: CreateRun, request: Request) -> dict[str, Any]:
        actor = principal(request)
        for attempt in range(2):
            if payload.library_id is None:
                if payload.source_key is not None:
                    raise RunConflict("source_library_required", 422)
                libraries = select_all(shared, actor)
                selected = all_library_profile(libraries)
                library_id = sorted(libraries)[0]
                model = payload.model or next(iter(selected.models), None)
            else:
                library_id = payload.library_id
                library = shared.select(actor, library_id)
                selected = InvestigationProfile(library.snapshot, library.models, library.version)
                model = payload.model or library.default_model
            if model is None:
                raise RunConflict("investigation_unavailable", 503)
            try:
                run_id = executor.create(
                    payload.request_id,
                    payload.query,
                    model,
                    library_id=library_id,
                    source_key=payload.source_key,
                    created_by=actor.id,
                    actor=actor,
                    audit_id=correlation(request),
                    selected=selected,
                    retrieval_provider=payload.retrieval_provider,
                    generation_provider=payload.generation_provider,
                )
            except RunConflict as exc:
                if exc.code != "stale_library_release" or attempt:
                    raise
            else:
                return public_run(executor, run_id, actor=actor)
        raise AssertionError("investigation retry did not return or raise")

    @router.get("")
    def listing(request: Request) -> dict[str, Any]:
        return {"schema_version": 1, "runs": store.list_runs(principal(request))}

    @router.get("/{run_id}")
    def get(run_id: str, request: Request) -> dict[str, Any]:
        return public_run(executor, run_id, actor=principal(request), audit_id=correlation(request))

    _install_citations(router, executor, shared)

    @router.post("/{run_id}/{action}")
    def command(run_id: str, action: str, payload: RunCommand, request: Request) -> dict[str, Any]:
        actor = principal(request)
        payload.validate_action(action)
        if action == "supplement":
            executor.check_wait_profile(run_id, actor, payload.version, payload.wait_id)
        store.command(
            run_id,
            payload.request_id,
            action,
            version=payload.version,
            wait_id=payload.wait_id,
            text=payload.text,
            actor=actor,
            audit_id=correlation(request),
        )
        return public_run(executor, run_id, actor=actor)

    @router.delete("/{run_id}")
    def delete(run_id: str, request: Request) -> dict[str, str]:
        store.delete(run_id, actor=principal(request), audit_id=correlation(request))
        return {"deleted": run_id}

    @router.get("/{run_id}/events")
    def events(
        run_id: str, request: Request, after: Annotated[int, Query(ge=0)] = 0
    ) -> dict[str, Any]:
        batch, _ = store.event_page(
            principal(request), run_id, after, audit_id=correlation(request)
        )
        return {"events": batch}

    @router.get("/{run_id}/stream")
    def stream(
        run_id: str,
        request: Request,
        after: Annotated[int, Query(ge=0)] = 0,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> StreamingResponse:
        actor = principal(request)
        if last_event_id is not None:
            try:
                after = int(last_event_id)
            except ValueError:
                raise RunConflict("invalid_event_cursor", 422) from None
        store.event_page(
            actor, run_id, after, limit=0, audit_id=correlation(request), action="stream"
        )

        return StreamingResponse(
            _frames(app, executor, request, actor, run_id=run_id, after=after),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )

    app.include_router(router)


async def _frames(
    app: FastAPI,
    executor: InvestigationExecutor,
    request: Request,
    actor: Principal,
    *,
    run_id: str,
    after: int,
) -> AsyncIterator[str]:
    store = executor.store
    cursor = after
    heartbeat = time.monotonic()
    while not executor.stop.is_set():
        try:
            # Read one frame under the current authorization and release all locks
            # before awaiting network I/O. Buffered history uses the same path.
            batch, terminal = await asyncio.to_thread(
                store.event_page,
                actor,
                run_id,
                cursor,
                limit=1,
            )
        except AccessDenied as exc:
            with suppress(DatabaseError):
                await asyncio.to_thread(app.state.log_denial, request, exc)
            yield f"event: access_revoked\ndata: {json.dumps({'code': str(exc)})}\n\n"
            return
        except (DatabaseError, RunConflict):
            return
        if batch:
            item = batch[0]
            cursor = item["seq"]
            data = json.dumps(item, ensure_ascii=False)
            yield f"id: {cursor}\nevent: run_event\ndata: {data}\n\n"
            continue
        if terminal:
            return
        if time.monotonic() - heartbeat >= 10:
            yield ": keep-alive\n\n"
            heartbeat = time.monotonic()
        await asyncio.sleep(0.2)
