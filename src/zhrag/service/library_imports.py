"""Admin-only HTTP boundary for web document import."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import FastAPI, Path, Request
from fastapi.responses import JSONResponse
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from zhrag.identity import AccessDenied, AuditEvent
from zhrag.library_imports import MAX_FILES, MAX_TOTAL_BYTES, ImportedFile, ImportErrorResponse
from zhrag.service.access import correlation, principal

if TYPE_CHECKING:
    from zhrag.library_imports import LibraryImports

_MAX_BODY = 6 * MAX_TOTAL_BYTES + 16_384
type Version = Annotated[str, Path(pattern=r"^import-[0-9a-f]{32}$")]


class FileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=150)]
    text: str


class PrepareImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_generation: Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]
    files: Annotated[list[FileInput], Field(min_length=1, max_length=MAX_FILES)]


async def _upload(request: Request) -> PrepareImport:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise ImportErrorResponse("invalid_import", 415)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_BODY:
            raise ImportErrorResponse("import_too_large", 413)
        body.extend(chunk)
    try:
        return PrepareImport.model_validate_json(body)
    except ValidationError:
        raise ImportErrorResponse("invalid_import") from None


def install_library_imports(app: FastAPI, imports: LibraryImports, libraries: set[str]) -> None:
    prefix = "/api/admin/imports"

    def check(library: str) -> None:
        if library not in libraries:
            raise ImportErrorResponse("library_not_found", 404)

    @app.exception_handler(ImportErrorResponse)
    async def import_error(_request: Request, exc: ImportErrorResponse) -> JSONResponse:
        return JSONResponse({"code": str(exc), "filename": exc.filename}, status_code=exc.status)

    @app.get(prefix)
    def list_libraries(request: Request) -> dict[str, Any]:
        return {"libraries": imports.libraries(principal(request), libraries)}

    @app.get(prefix + "/{library}")
    def status(request: Request, library: str) -> dict[str, Any]:
        actor = principal(request)
        imports.authorize(actor)
        check(library)
        return imports.status(actor, library)

    @app.post(prefix + "/{library}/{version}", status_code=201)
    async def prepare(request: Request, library: str, version: Version) -> dict[str, Any]:
        actor = principal(request)
        await run_in_threadpool(imports.authorize, actor)
        check(library)
        body = await _upload(request)
        try:
            draft = await run_in_threadpool(
                imports.prepare,
                actor,
                library,
                version,
                body.base_generation,
                [ImportedFile(file.name, file.text) for file in body.files],
            )
        except (AccessDenied, DatabaseError, ImportErrorResponse):
            raise
        except Exception:
            await run_in_threadpool(
                imports.record_failure,
                AuditEvent(
                    "library.prepare",
                    "library_release",
                    correlation(request),
                    version,
                    actor.id,
                    result="failed",
                    library_id=library,
                ),
            )
            raise ImportErrorResponse("import_failed", 502) from None
        return asdict(draft)

    @app.post(prefix + "/{library}/{version}/publish")
    def publish(request: Request, library: str, version: Version) -> dict[str, Any]:
        actor = principal(request)
        imports.authorize(actor)
        check(library)
        return asdict(imports.publish(actor, library, version))
