"""Admin-only HTTP boundary for web document import."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import asdict
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import FastAPI, Path, Request
from fastapi.responses import JSONResponse
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from zhrag.identity import AccessDenied, AuditEvent, Principal
from zhrag.library_catalog import LibraryCatalog
from zhrag.library_imports import (
    MAX_FILES,
    MAX_TOTAL_BYTES,
    ImportDraft,
    ImportedFile,
    ImportErrorResponse,
)
from zhrag.library_releases import ReleaseState
from zhrag.service.access import correlation, principal
from zhrag.service.library_documents import install_library_documents

if TYPE_CHECKING:
    from zhrag.directory_ingestion import DirectoryIngestion
    from zhrag.library_imports import LibraryImports

_MAX_BODY = 6 * MAX_TOTAL_BYTES + 16_384
type Version = Annotated[str, Path(pattern=r"^import-[0-9a-f]{32}$")]
type Generation = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]
type PublishedVersion = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]


class FileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=150)]
    text: str


class PrepareImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_generation: Generation
    files: Annotated[list[FileInput], Field(min_length=1, max_length=MAX_FILES)]


class PrepareRemoval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_generation: Generation
    document_ids: Annotated[list[Annotated[str, Field(min_length=1)]], Field(min_length=1)]


class Rollback(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: PublishedVersion
    previous_version: PublishedVersion
    generation: Generation
    request_id: Annotated[str, Field(pattern=r"^rollback-[0-9a-f]{32}$")]


class CreateLibrary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=100)]
    request_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


async def _body[T: BaseModel](
    request: Request, model: type[T], code: str, *, limit: int = _MAX_BODY
) -> T:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise ImportErrorResponse(code, 415)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise ImportErrorResponse("import_too_large", 413)
        body.extend(chunk)
    try:
        return model.model_validate_json(body)
    except ValidationError:
        raise ImportErrorResponse(code) from None


def _install_catalog(
    app: FastAPI,
    imports: LibraryImports,
    libraries: Collection[str],
    catalog: LibraryCatalog | None,
) -> None:
    prefix = "/api/admin/imports"

    @app.get(prefix)
    def list_libraries(request: Request) -> dict[str, Any]:
        return {
            "libraries": imports.libraries(principal(request), libraries),
            "create_library": catalog is not None,
        }

    @app.post(prefix, status_code=201)
    async def create_library(request: Request) -> dict[str, Any]:
        actor = principal(request)
        await run_in_threadpool(imports.authorize, actor)
        if catalog is None:
            raise ImportErrorResponse("library_creation_disabled", 409)
        body = await _body(request, CreateLibrary, "invalid_library", limit=4096)
        return await run_in_threadpool(catalog.create, actor, body.name, body.request_id)


def install_library_imports(
    app: FastAPI,
    imports: LibraryImports,
    libraries: Collection[str],
    directories: DirectoryIngestion | None = None,
    *,
    catalog: LibraryCatalog | None = None,
) -> None:
    prefix = "/api/admin/imports"
    _install_catalog(app, imports, libraries, catalog)

    def check(library: str) -> None:
        if library not in libraries:
            raise ImportErrorResponse("library_not_found", 404)

    @app.exception_handler(ImportErrorResponse)
    async def import_error(request: Request, exc: ImportErrorResponse) -> JSONResponse:
        return JSONResponse(
            {
                "code": exc.code,
                "filename": exc.filename,
                "details": exc.details,
                "request_id": getattr(request.state, "correlation", None),
            },
            status_code=exc.status,
        )

    @app.get(prefix + "/{library}")
    def status(request: Request, library: str) -> dict[str, Any]:
        actor = principal(request)
        imports.authorize(actor)
        check(library)
        value = imports.status(actor, library)
        if directories is not None:
            value["directory_ingestion"] = True
        return value

    async def prepare_draft(
        request: Request,
        actor: Principal,
        library: str,
        version: str,
        operation: Callable[[], ImportDraft],
    ) -> dict[str, Any]:
        try:
            draft = await run_in_threadpool(operation)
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

    if directories is not None:
        from zhrag.service.directory_ingestion import install_directory_ingestion  # noqa: PLC0415

        install_directory_ingestion(app, directories, imports, libraries, prepare_draft)

    install_library_documents(app, imports, directories, check)

    from zhrag.service.knowledge_corrections import install_knowledge_corrections  # noqa: PLC0415

    install_knowledge_corrections(app, imports, directories, check, prepare_draft)

    @app.post(prefix + "/{library}/rollback")
    async def rollback(request: Request, library: str) -> dict[str, Any]:
        actor = principal(request)
        await run_in_threadpool(imports.authorize, actor)
        check(library)
        body = await _body(request, Rollback, "invalid_rollback")
        expected = ReleaseState(body.version, body.previous_version, body.generation)
        receipt = await run_in_threadpool(
            imports.rollback, actor, library, expected, body.request_id
        )
        return asdict(receipt)

    @app.post(prefix + "/{library}/{version}", status_code=201)
    async def prepare(request: Request, library: str, version: Version) -> dict[str, Any]:
        actor = principal(request)
        await run_in_threadpool(imports.authorize, actor)
        check(library)
        body = await _body(request, PrepareImport, "invalid_import")
        files = [ImportedFile(file.name, file.text) for file in body.files]
        return await prepare_draft(
            request,
            actor,
            library,
            version,
            lambda: imports.prepare(actor, library, version, body.base_generation, files),
        )

    @app.post(prefix + "/{library}/{version}/remove", status_code=201)
    async def remove(request: Request, library: str, version: Version) -> dict[str, Any]:
        actor = principal(request)
        await run_in_threadpool(imports.authorize, actor)
        check(library)
        body = await _body(request, PrepareRemoval, "invalid_removal")
        return await prepare_draft(
            request,
            actor,
            library,
            version,
            lambda: imports.prepare_removal(
                actor, library, version, body.base_generation, body.document_ids
            ),
        )

    @app.post(prefix + "/{library}/{version}/publish")
    def publish(request: Request, library: str, version: Version) -> dict[str, Any]:
        actor = principal(request)
        imports.authorize(actor)
        check(library)
        return asdict(imports.publish(actor, library, version))
