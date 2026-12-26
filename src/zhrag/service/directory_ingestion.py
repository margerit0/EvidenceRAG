"""Authenticated streaming uploads and review of directory intake batches."""

from __future__ import annotations

import hashlib
from collections.abc import Collection
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import FastAPI, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from zhrag.directory_ingestion import MAX_DIRECTORY_FILES, DirectoryIngestion, UploadFile
from zhrag.feishu_app import FeishuApp, FeishuScope
from zhrag.feishu_credentials import MAX_APP_SECRET_LENGTH
from zhrag.feishu_ingestion import FeishuIngestion
from zhrag.github_app import GitHubApp, GitHubScope
from zhrag.github_credentials import MAX_PRIVATE_KEY_BYTES
from zhrag.github_ingestion import GitHubIngestion
from zhrag.io_utils import seal_binary, staged_binary
from zhrag.library_imports import ImportErrorResponse
from zhrag.service.access import principal
from zhrag.service.document_view import document_view, original_response
from zhrag.service.library_imports import Generation, _body

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from zhrag.identity import Principal
    from zhrag.library_imports import ImportDraft, LibraryImports


type Identifier = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
type Ordinal = Annotated[int, Path(ge=0, lt=MAX_DIRECTORY_FILES)]


class SourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=150)]


class GitHubInput(SourceInput):
    app_id: Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)] | None = None
    installation: Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]
    repository_id: Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]
    owner: Annotated[str, Field(min_length=1, max_length=100)]
    repository: Annotated[str, Field(min_length=1, max_length=100)]
    branch: Annotated[str, Field(min_length=1, max_length=255)]
    directory: Annotated[str, Field(max_length=512)] = ""
    interval_seconds: Annotated[int, Field(strict=True, ge=60, le=86400)] = 300
    readers_confirmed: Literal[True]


class GitHubPrivateKeyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    private_key: Annotated[str, Field(min_length=1, max_length=MAX_PRIVATE_KEY_BYTES, repr=False)]


class FeishuInput(SourceInput):
    app_id: Annotated[str, Field(min_length=1, max_length=128)]
    kind: Literal["wiki", "drive"]
    root_token: Annotated[str, Field(min_length=1, max_length=128)]
    web_host: Annotated[str, Field(min_length=1, max_length=80)]
    interval_seconds: Annotated[int, Field(strict=True, ge=60, le=86400)] = 300
    readers_confirmed: Literal[True]
    use_saved_app: Annotated[bool, Field(strict=True)] = False


class FeishuCredentialsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app_secret: Annotated[str, Field(min_length=1, max_length=MAX_APP_SECRET_LENGTH, repr=False)]


class FileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Annotated[str, Field(min_length=1, max_length=512)]
    size: Annotated[int, Field(strict=True, ge=0)]


class BatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    files: Annotated[list[FileInput], Field(min_length=1, max_length=MAX_DIRECTORY_FILES)]


class PrepareInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_generation: Generation
    skip_failed: bool = False
    remove: Annotated[list[Annotated[str, Field(max_length=1024)]], Field(max_length=50)] = Field(
        default_factory=list
    )


async def _receive(
    request: Request,
    directories: DirectoryIngestion,
    actor: Principal,
    library: str,
    batch: str,
    *,
    ordinal: int,
) -> None:
    if request.headers.get("content-type") != "application/octet-stream":
        raise ImportErrorResponse("invalid_directory_upload", 415)
    size = await run_in_threadpool(directories.upload_size, actor, library, batch, ordinal)
    digest = hashlib.sha256()
    received = 0
    try:
        with staged_binary(directories.originals) as (path, stream):
            async for chunk in request.stream():
                received += len(chunk)
                if received > size:
                    raise ImportErrorResponse("upload_size_mismatch", 413)
                digest.update(chunk)
                await run_in_threadpool(stream.write, chunk)
            if received != size:
                raise ImportErrorResponse("upload_size_mismatch")
            await run_in_threadpool(seal_binary, stream)
            await run_in_threadpool(
                directories.accept_upload,
                actor,
                library,
                batch,
                ordinal,
                staged=path,
                digest=digest.hexdigest(),
            )
    except OSError:
        raise ImportErrorResponse("original_unavailable", 503) from None


def install_directory_ingestion(
    app: FastAPI,
    directories: DirectoryIngestion,
    imports: LibraryImports,
    libraries: Collection[str],
    prepare_draft: Callable[
        [Request, Principal, str, str, Callable[[], ImportDraft]], Awaitable[dict[str, Any]]
    ],
) -> None:
    prefix = "/api/admin/directory-ingestion/{library}"
    github = GitHubIngestion(directories, GitHubApp.from_environment())

    def actor_for(request: Request, library: str) -> Principal:
        actor = principal(request)
        imports.authorize(actor)
        if library not in libraries:
            raise ImportErrorResponse("library_not_found", 404)
        return actor

    _install_feishu(app, prefix, directories, actor_for)

    @app.get(prefix + "/github-apps")
    def github_apps(request: Request, library: str) -> dict[str, Any]:
        return {"apps": github.credentials.catalog(actor_for(request, library), library)}

    @app.put(prefix + "/github-apps/{app_id}")
    async def github_app_save(
        request: Request,
        library: str,
        app_id: Annotated[int, Path(ge=1, le=2**53 - 1)],
    ) -> dict[str, Any]:
        actor = await run_in_threadpool(actor_for, request, library)
        body = await _body(
            request, GitHubPrivateKeyInput, "invalid_github_private_key", limit=32 * 1024
        )
        return await run_in_threadpool(
            github.credentials.save, actor, library, app_id, body.private_key.encode("utf-8")
        )

    @app.get(prefix)
    def catalog(request: Request, library: str) -> dict[str, Any]:
        return directories.catalog(actor_for(request, library), library)

    @app.post(prefix + "/sources/{source}", status_code=204)
    async def source_create(request: Request, library: str, source: Identifier) -> None:
        actor = await run_in_threadpool(actor_for, request, library)
        body = await _body(request, SourceInput, "invalid_directory_source")
        await run_in_threadpool(directories.create_source, actor, library, source, body.name)

    @app.post(prefix + "/github/{source}", status_code=204)
    async def github_create(request: Request, library: str, source: Identifier) -> None:
        actor = await run_in_threadpool(actor_for, request, library)
        body = await _body(request, GitHubInput, "invalid_github_scope")
        try:
            scope = GitHubScope(
                body.installation,
                body.repository_id,
                body.owner,
                body.repository,
                body.branch,
                body.directory,
            )
        except (ValueError, UnicodeError):
            raise ImportErrorResponse("invalid_github_scope") from None
        await run_in_threadpool(
            github.create,
            actor,
            library,
            source,
            body.name,
            scope,
            interval=body.interval_seconds,
            app_id=body.app_id,
        )

    @app.post(prefix + "/github/{source}/{action}", status_code=204)
    def github_command(
        request: Request,
        library: str,
        source: Identifier,
        action: Literal["sync", "isolate", "restore"],
    ) -> None:
        github.command(actor_for(request, library), library, source, action)

    @app.post(prefix + "/batches/{batch}", status_code=204)
    async def batch_create(request: Request, library: str, batch: Identifier) -> None:
        actor = await run_in_threadpool(actor_for, request, library)
        body = await _body(request, BatchInput, "invalid_directory_batch")
        files = [UploadFile.normalize(file.path, file.size) for file in body.files]
        await run_in_threadpool(
            directories.create_batch, actor, library, batch, body.source_id, files
        )

    @app.get(prefix + "/batches/{batch}")
    def batch_status(request: Request, library: str, batch: Identifier) -> dict[str, Any]:
        return directories.status(actor_for(request, library), library, batch)

    @app.put(prefix + "/batches/{batch}/files/{ordinal}", status_code=204)
    async def upload(request: Request, library: str, batch: Identifier, ordinal: Ordinal) -> None:
        actor = await run_in_threadpool(actor_for, request, library)
        await _receive(request, directories, actor, library, batch, ordinal=ordinal)

    @app.get(prefix + "/batches/{batch}/files/{ordinal}/original")
    def original(
        request: Request, library: str, batch: Identifier, ordinal: Ordinal, inline: bool = False
    ) -> Response:
        name, raw = directories.original(actor_for(request, library), library, batch, ordinal)
        return original_response(name, raw, inline=inline)

    @app.get(prefix + "/batches/{batch}/files/{ordinal}/review")
    def review(request: Request, library: str, batch: Identifier, ordinal: Ordinal) -> Response:
        row = directories.review(actor_for(request, library), library, batch, ordinal)
        if row["original_sha256"] is None:
            raise ImportErrorResponse("original_not_found", 404)
        return document_view(row, "./original")

    @app.get(prefix + "/batches/{batch}/files/{ordinal}/preview")
    def preview(request: Request, library: str, batch: Identifier, ordinal: Ordinal) -> Response:
        value = directories.preview(actor_for(request, library), library, batch, ordinal)
        return Response(
            value,
            media_type="text/plain",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.post(prefix + "/batches/{batch}/retry", status_code=204)
    def retry(request: Request, library: str, batch: Identifier) -> None:
        directories.retry(actor_for(request, library), library, batch)

    @app.post(prefix + "/batches/{batch}/prepare", status_code=201)
    async def prepare(request: Request, library: str, batch: Identifier) -> dict[str, Any]:
        actor = await run_in_threadpool(actor_for, request, library)
        body = await _body(request, PrepareInput, "invalid_directory_batch")
        change = await run_in_threadpool(
            directories.preparation,
            actor,
            library,
            batch,
            body.base_generation,
            skip_failed=body.skip_failed,
            remove=body.remove,
        )
        return await prepare_draft(
            request,
            actor,
            library,
            change.version,
            lambda: imports.prepare_directory(
                actor,
                library,
                change.version,
                body.base_generation,
                plans=change.plans,
                removing=change.removing,
                skipped=change.skipped,
                github_batch=change.github_batch,
                feishu_batch=change.feishu_batch,
            ),
        )


def _install_feishu(
    app: FastAPI,
    prefix: str,
    directories: DirectoryIngestion,
    actor_for: Callable[[Request, str], Principal],
) -> None:
    feishu = FeishuIngestion(directories, FeishuApp.from_environment())

    @app.get(prefix + "/feishu-apps")
    def feishu_apps(request: Request, library: str) -> dict[str, Any]:
        return {"apps": feishu.credentials.catalog(actor_for(request, library), library)}

    @app.put(prefix + "/feishu-apps/{app_id}")
    async def feishu_app_save(
        request: Request,
        library: str,
        app_id: Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,128}$")],
    ) -> dict[str, Any]:
        actor = await run_in_threadpool(actor_for, request, library)
        body = await _body(
            request, FeishuCredentialsInput, "invalid_feishu_credentials", limit=4096
        )
        return await run_in_threadpool(
            feishu.credentials.save, actor, library, app_id, body.app_secret
        )

    @app.post(prefix + "/feishu/{source}", status_code=204)
    async def feishu_create(request: Request, library: str, source: Identifier) -> None:
        actor = await run_in_threadpool(actor_for, request, library)
        body = await _body(request, FeishuInput, "invalid_feishu_scope")
        try:
            scope = FeishuScope(body.app_id, body.kind, body.root_token, body.web_host)
        except ValueError:
            raise ImportErrorResponse("invalid_feishu_scope") from None
        await run_in_threadpool(
            feishu.create,
            actor,
            library,
            source,
            body.name,
            scope,
            interval=body.interval_seconds,
            use_saved_app=body.use_saved_app,
        )

    @app.post(prefix + "/feishu/{source}/{action}", status_code=204)
    def feishu_command(
        request: Request,
        library: str,
        source: Identifier,
        action: Literal["sync", "isolate", "restore", "app"],
    ) -> None:
        actor = actor_for(request, library)
        if action == "app":
            feishu.bind_app(actor, library, source)
        else:
            feishu.command(actor, library, source, action)
