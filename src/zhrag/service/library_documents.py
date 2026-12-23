"""Protected file content and original views for the management workspace."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import urlencode

from fastapi import FastAPI, Query, Request, Response

from zhrag.library_documents import LibraryDocuments
from zhrag.library_imports import ImportErrorResponse
from zhrag.library_releases import ReleaseState
from zhrag.service.access import principal
from zhrag.service.document_view import document_view, original_response

if TYPE_CHECKING:
    from zhrag.directory_ingestion import DirectoryIngestion
    from zhrag.identity import Principal
    from zhrag.library_imports import LibraryImports

type VersionQuery = Annotated[str, Query(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]
type DocumentQuery = Annotated[str, Query(min_length=1, max_length=1024)]


def install_library_documents(
    app: FastAPI,
    imports: LibraryImports,
    directories: DirectoryIngestion | None,
    check: Callable[[str], None],
) -> None:
    prefix = "/api/admin/imports/{library}"

    def reader(request: Request, library: str) -> tuple[Principal, LibraryDocuments]:
        actor = principal(request)
        imports.authorize(actor)
        check(library)
        return actor, LibraryDocuments(imports.registry, imports.connections)

    def original_for(library: str, content: dict[str, Any]) -> dict[str, Any] | None:
        if directories is None or not content["id"].startswith("directory-"):
            return None
        return directories.cited_file(
            library, content["version"], content["id"], content["chunks"][0]["id"]
        )

    @app.get(prefix + "/documents/content")
    def content(
        request: Request, library: str, version: VersionQuery, document_id: DocumentQuery
    ) -> dict[str, Any]:
        actor, documents = reader(request, library)
        value = documents.content(actor, library, version, document_id)
        original = original_for(library, value)
        query = "?" + urlencode({"version": version, "document_id": document_id})
        base = request.url.path.removesuffix("/content")
        value["original_url"] = base + "/original" + query if original else None
        value["review_url"] = base + "/review" + query if original else None
        # Original lookup is another database operation; recheck before returning it.
        documents._authorize(actor, library)
        return value

    @app.get(prefix + "/documents/original")
    def original(
        request: Request,
        library: str,
        version: VersionQuery,
        document_id: DocumentQuery,
        inline: bool = False,
    ) -> Response:
        actor, documents = reader(request, library)
        value = documents.content(actor, library, version, document_id)
        row = original_for(library, value)
        if directories is None or row is None:
            raise ImportErrorResponse("original_not_found", 404)
        raw = directories.read_original(row)
        documents._authorize(actor, library)
        return original_response(row["path"], raw, inline=inline)

    @app.get(prefix + "/documents/review")
    def review(
        request: Request, library: str, version: VersionQuery, document_id: DocumentQuery
    ) -> Response:
        actor, documents = reader(request, library)
        value = documents.content(actor, library, version, document_id)
        row = original_for(library, value)
        if row is None:
            raise ImportErrorResponse("original_not_found", 404)
        documents._authorize(actor, library)
        query = "?" + urlencode({"version": version, "document_id": document_id})
        return document_view(row, "./original" + query, release=version)

    @app.get(prefix + "/rollback-preview")
    def rollback_preview(
        request: Request,
        library: str,
        version: VersionQuery,
        previous_version: VersionQuery,
        generation: Annotated[int, Query(ge=0, le=2**53 - 1)],
    ) -> dict[str, Any]:
        actor, documents = reader(request, library)
        return documents.rollback_preview(
            actor, library, ReleaseState(version, previous_version, generation)
        )
