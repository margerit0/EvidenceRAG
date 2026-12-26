"""Shared-service authentication and library selection at the HTTP boundary."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from zhrag.agent import DocumentAgent
from zhrag.identity import AccessDenied, AuditEvent, IdentityStore, LibraryAccessConflict, Principal
from zhrag.investigation_store import InvestigationStore
from zhrag.retrieval.online import OnlineRetriever

if TYPE_CHECKING:
    from zhrag.directory_ingestion import DirectoryIngestion
    from zhrag.library_imports import LibraryImports

_COOKIE = "zhrag_session"
_PUBLIC = {("GET", "/api/capabilities"), ("POST", "/api/session/login")}


@dataclass(frozen=True, slots=True)
class LibraryRuntime:
    retriever: OnlineRetriever
    snapshot: str
    models: Mapping[str, DocumentAgent]
    version: str | None = None

    def __post_init__(self) -> None:
        if not self.snapshot or any(
            agent.retriever is not self.retriever for agent in self.models.values()
        ):
            raise ValueError("library models must use the selected library's immutable index")

    @property
    def default_model(self) -> str | None:
        return next(iter(self.models), None)


@dataclass(frozen=True, slots=True)
class SharedService:
    identity: IdentityStore
    libraries: Mapping[str, LibraryRuntime]
    origin: str
    current_runtime: Callable[[str], LibraryRuntime] | None = None
    historical_runtime: Callable[[str, str | None, str], LibraryRuntime] | None = None
    readiness: Callable[[], None] | None = None
    library_imports: LibraryImports | None = None
    directory_ingestion: DirectoryIngestion | None = None

    def __post_init__(self) -> None:
        parsed = urlsplit(self.origin)
        if (
            not self.libraries
            or not parsed.hostname
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
            or not (
                parsed.scheme == "https"
                or (
                    parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
                )
            )
        ):
            raise ValueError("shared service requires libraries and an HTTPS or loopback origin")

    def select(
        self, actor: Principal, library_id: str | None, *, allow_unpublished: bool = False
    ) -> LibraryRuntime:
        if library_id is None:
            raise AccessDenied("library")
        self.identity.authorize(actor, library_id)
        runtime = self.libraries.get(library_id)
        if runtime is None:
            raise AccessDenied("library", library_id, library_id=library_id)
        if self.current_runtime:
            runtime = self.current_runtime(library_id)
            if runtime.version is None and not allow_unpublished:
                raise HTTPException(409, detail={"code": "library_unpublished"})
        return runtime

    def session_info(self, actor: Principal) -> dict[str, Any]:
        return {
            "user": {"id": actor.id, "username": actor.username, "is_admin": actor.is_admin},
            "library_imports": actor.is_admin and self.library_imports is not None,
            "libraries": [
                item
                for item in self.identity.visible_libraries(actor)
                if item["id"] in self.libraries
            ],
        }


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Annotated[str, Field(min_length=1, max_length=64)]
    password: Annotated[str, Field(min_length=1, max_length=256, repr=False)]


class LibraryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    all_users: StrictBool
    member_ids: set[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]]


class EditLibraryAccess(LibraryPolicy):
    expected: LibraryPolicy


def principal(request: Request) -> Principal:
    actor = getattr(request.state, "principal", None)
    if not isinstance(actor, Principal):
        raise AccessDenied(status=401)
    return actor


def correlation(request: Request) -> str:
    return str(request.state.correlation)


def database_unavailable() -> JSONResponse:
    return JSONResponse(
        {"code": "database_unavailable", "message": "Shared service temporarily unavailable."},
        status_code=503,
        headers={"Cache-Control": "no-store"},
    )


def install_access(app: FastAPI, shared: SharedService, store: InvestigationStore) -> None:
    identity = shared.identity
    secure = shared.origin.startswith("https://")

    def log_denial(request: Request, exc: AccessDenied) -> None:
        actor = getattr(request.state, "principal", None)
        identity.record(
            AuditEvent(
                "access.denied",
                exc.resource_type,
                correlation(request),
                exc.resource_id,
                actor.id if isinstance(actor, Principal) else None,
                result="denied",
                library_id=exc.library_id,
            )
        )

    # The SSE iterator can encounter a denial after HTTP headers were sent.
    app.state.log_denial = log_denial

    @app.exception_handler(AccessDenied)
    async def denied(request: Request, exc: AccessDenied) -> JSONResponse:
        try:
            await run_in_threadpool(log_denial, request, exc)
        except DatabaseError:
            return database_unavailable()
        return JSONResponse(
            {"code": str(exc), "message": str(exc)},
            status_code=exc.status,
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(DatabaseError)
    async def unavailable(request: Request, exc: DatabaseError) -> JSONResponse:
        logging.getLogger(__name__).error(
            "Database request failed: request_id=%s method=%s path=%s",
            correlation(request),
            request.method,
            request.url.path,
            exc_info=exc,
        )
        return database_unavailable()

    @app.middleware("http")
    async def guard_api(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        request.state.correlation = uuid.uuid4().hex
        try:
            origin = request.headers.get("origin")
            if request.method not in {"GET", "HEAD", "OPTIONS"} and origin not in {
                None,
                shared.origin,
            }:
                raise AccessDenied("api")
            if (request.method, request.url.path) not in _PUBLIC:
                actor = await run_in_threadpool(identity.authenticate, request.cookies.get(_COOKIE))
                if actor is None:
                    raise AccessDenied(status=401)
                request.state.principal = actor
            response = await call_next(request)
        except AccessDenied as exc:
            response = await denied(request, exc)
        except DatabaseError as exc:
            response = await unavailable(request, exc)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Request-ID": correlation(request),
                "X-Content-Type-Options": "nosniff",
            }
        )
        return response

    @app.post("/api/session/login")
    def login(payload: LoginRequest, request: Request, response: Response) -> Any:
        token = identity.sign_in(payload.username, payload.password, correlation(request))
        if token is None:
            return JSONResponse(
                {"code": "invalid_credentials", "message": "Invalid credentials."}, status_code=401
            )
        previous = identity.authenticate(request.cookies.get(_COOKIE))
        if previous:
            identity.sign_out(previous, correlation(request))
        actor = identity.authenticate(token)
        if actor is None:
            raise AccessDenied(status=401)
        info = shared.session_info(actor)
        response.set_cookie(
            _COOKIE, token, max_age=12 * 3600, httponly=True, secure=secure, samesite="strict"
        )
        return info

    @app.get("/api/session")
    def session(request: Request) -> dict[str, Any]:
        return shared.session_info(principal(request))

    @app.post("/api/session/logout", status_code=204)
    def logout(request: Request) -> Response:
        identity.sign_out(principal(request), correlation(request))
        response = Response(status_code=204)
        response.delete_cookie(_COOKIE, httponly=True, secure=secure, samesite="strict")
        return response

    _install_administration(app, shared, store)


def _install_administration(app: FastAPI, shared: SharedService, store: InvestigationStore) -> None:
    identity = shared.identity

    def library_admin(request: Request, library_id: str) -> Principal:
        actor = principal(request)
        if not actor.is_admin:
            raise AccessDenied("administration")
        if library_id not in shared.libraries:
            raise AccessDenied("library", status=404)
        return actor

    @app.exception_handler(LibraryAccessConflict)
    async def policy_conflict(request: Request, exc: LibraryAccessConflict) -> JSONResponse:
        return JSONResponse({"code": str(exc)}, status_code=409)

    @app.get("/api/admin/access")
    def administration(request: Request) -> dict[str, list[dict[str, Any]]]:
        return identity.administration(principal(request), shared.libraries)

    @app.put("/api/admin/libraries/{library_id}/access", status_code=204)
    def edit_access(request: Request, library_id: str, payload: EditLibraryAccess) -> Response:
        identity.set_library_access(
            library_admin(request, library_id),
            library_id,
            all_users=payload.all_users,
            members=payload.member_ids,
            expected_all_users=payload.expected.all_users,
            expected_members=payload.expected.member_ids,
            request_id=correlation(request),
            fence_nonmembers=lambda db, library: store.fence_library(
                db, library, nonmembers_only=True
            ),
        )
        return Response(status_code=204)

    @app.put("/api/admin/libraries/{library_id}/members/{user_id}", status_code=204)
    @app.delete("/api/admin/libraries/{library_id}/members/{user_id}", status_code=204)
    def membership(request: Request, library_id: str, user_id: str) -> Response:
        identity.set_membership(
            library_admin(request, library_id),
            user_id,
            library_id,
            grant=request.method == "PUT",
            request_id=correlation(request),
            fence=store.fence_access,
        )
        return Response(status_code=204)

    @app.post("/api/admin/users/{user_id}/disable", status_code=204)
    def disable(request: Request, user_id: str) -> Response:
        identity.disable(principal(request), user_id, correlation(request), store.fence_access)
        return Response(status_code=204)

    @app.get("/api/admin/audit")
    def audit(
        request: Request,
        *,
        user_id: Annotated[str | None, Query(max_length=64)] = None,
        resource_type: Annotated[str | None, Query(max_length=40)] = None,
        resource_id: Annotated[str | None, Query(max_length=64)] = None,
        library_id: Annotated[str | None, Query(max_length=64)] = None,
        before: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
    ) -> dict[str, Any]:
        return {
            "events": identity.audits(
                principal(request),
                user_id=user_id,
                resource_type=resource_type,
                resource_id=resource_id,
                library_id=library_id,
                before=before,
                limit=limit,
            )
        }
