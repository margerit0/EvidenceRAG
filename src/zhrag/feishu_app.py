"""Read-only Feishu Open Platform client for an enterprise custom app."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING, Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

_API = "https://open.feishu.cn/open-apis"
_TOKEN = "/auth/v3/tenant_access_token/internal"
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.feishu\.cn")
_MAX_JSON = 8 * 1024**2


class FeishuError(Exception):
    def __init__(self, code: str, *, isolate: bool = False, retry: int = 60):
        super().__init__(code)
        self.code, self.isolate, self.retry = code, isolate, retry


@dataclass(frozen=True, slots=True)
class FeishuScope:
    app_id: str
    kind: str
    root_token: str
    web_host: str

    def __post_init__(self) -> None:
        identifier(self.app_id)
        identifier(self.root_token)
        if self.kind not in {"wiki", "drive"} or not _HOST.fullmatch(self.web_host):
            raise ValueError("invalid_feishu_scope")

    def link(self, kind: str, token: str) -> str:
        route = "sheets" if kind == "sheet" else kind
        return f"https://{self.web_host}/{route}/{identifier(token)}"


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("invalid_feishu_identifier")
    return value


def mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("invalid_feishu_object")
    return value


def records(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError("invalid_feishu_list")
    return [mapping(item) for item in value]


def page(
    data: dict[str, Any], items: str, token: str = "page_token"
) -> tuple[list[dict[str, Any]], str | None]:
    more, cursor = data.get("has_more"), data.get(token)
    if type(more) is not bool or (
        more and (not isinstance(cursor, str) or not cursor or len(cursor) > 4096)
    ):
        raise ValueError("invalid_feishu_page")
    return records(data.get(items, [] if not more else None)), cursor if more else None


def _failure(status: int, vendor: Any, message: Any, retry: str = "") -> FeishuError:  # noqa: PLR0911
    vendor = vendor if type(vendor) is int else None
    if status == 429 or vendor == 99991400:
        return FeishuError(
            "feishu_rate_limited", retry=max(60, min(3600, int(retry))) if retry.isdecimal() else 60
        )
    if vendor in {99991662, 99991673}:
        return FeishuError("feishu_app_revoked", isolate=True)
    if vendor in {99991663, 99991665} or status == 401:
        return FeishuError("feishu_token_expired")
    if vendor == 99991672:
        return FeishuError("feishu_scope_denied", isolate=True)
    if status in {403, 404} or vendor in {1061004, 1061007, 1069304, 131006, 1770032, 1770002}:
        return FeishuError("feishu_access_unverified", isolate=True)
    if isinstance(message, str) and re.search(
        r"(page.?token.*(?:invalid|expired)|(?:invalid|expired).*page.?token)", message, re.I
    ):
        return FeishuError("feishu_cursor_invalid")
    if status >= 500:
        return FeishuError("feishu_network")
    return FeishuError("feishu_request_failed")


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(  # noqa: PLR0917
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        # Never forward app credentials to an origin supplied by a response.
        return None


def _request(path: str, token: str, body: dict[str, str] | None, limit: int) -> bytes:
    headers = {
        "User-Agent": "EvidenceRAG-Feishu/1",
        "Content-Type": "application/json; charset=utf-8",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    payload = json.dumps(body).encode() if body is not None else None
    try:
        with build_opener(_NoRedirects()).open(
            Request(_API + path, data=payload, headers=headers), timeout=20
        ) as response:
            raw: bytes = response.read(limit + 1)
            json_download = (
                path.partition("?")[0].endswith("/download")
                and response.headers.get_content_type() == "application/json"
                and not response.headers.get("Content-Disposition")
            )
    except HTTPError as exc:
        with exc:
            try:
                detail = mapping(json.loads(exc.read(16384)))
            except (OSError, ValueError):
                detail = {}
        raise _failure(
            exc.code, detail.get("code"), detail.get("msg"), exc.headers.get("Retry-After", "")
        ) from None
    except (URLError, OSError):
        raise FeishuError("feishu_network") from None
    if len(raw) > limit:
        raise FeishuError("feishu_response_limit")
    if json_download:
        try:
            detail = mapping(json.loads(raw))
        except ValueError:
            raise FeishuError("feishu_invalid_response") from None
        raise _failure(200, detail.get("code"), detail.get("msg"))
    return raw


class FeishuApp:
    def __init__(
        self,
        app_id: str,
        secret: str,
        *,
        transport: Callable[[str, str, dict[str, str] | None, int], bytes] = _request,
    ):
        self.app_id, self._secret, self._transport = app_id, secret, transport
        self._token, self._expires = "", 0.0

    @classmethod
    def from_environment(cls) -> FeishuApp:
        return cls(os.getenv("ZHRAG_FEISHU_APP_ID", ""), os.getenv("ZHRAG_FEISHU_APP_SECRET", ""))

    @staticmethod
    def _json(raw: bytes) -> dict[str, Any]:
        try:
            data = mapping(json.loads(raw))
        except ValueError:
            raise FeishuError("feishu_invalid_response") from None
        code = data.get("code")
        if type(code) is not int:
            raise FeishuError("feishu_invalid_response")
        if code:
            raise _failure(200, code, data.get("msg"))
        return data

    def _access_token(self, app_id: str) -> str:
        if not self.app_id or self.app_id != app_id or not self._secret:
            raise FeishuError("feishu_credentials", isolate=True)
        if time.monotonic() >= self._expires:
            try:
                payload = self._json(
                    self._transport(
                        _TOKEN, "", {"app_id": self.app_id, "app_secret": self._secret}, _MAX_JSON
                    )
                )
            except FeishuError as exc:
                if exc.code in {
                    "feishu_request_failed",
                    "feishu_token_expired",
                    "feishu_access_unverified",
                }:
                    raise FeishuError("feishu_credentials", isolate=True) from None
                raise
            token, expiry = payload.get("tenant_access_token"), payload.get("expire")
            if (
                not isinstance(token, str)
                or not token.startswith("t-")
                or type(expiry) is not int
                or expiry <= 0
            ):
                raise FeishuError("feishu_invalid_response")
            self._token = token
            self._expires = time.monotonic() + max(0, expiry - 30)
        return self._token

    def verify(self) -> None:
        """Validate app credentials without returning an access token."""
        self._access_token(self.app_id)

    def _get(
        self,
        scope: FeishuScope,
        path: str,
        params: Mapping[str, str | int],
        *,
        limit: int,
        binary: bool = False,
    ) -> Any:
        if params:
            path += "?" + urlencode(params)
        for refresh in (False, True):
            try:
                raw = self._transport(path, self._access_token(scope.app_id), None, limit)
                if binary:
                    return raw
                return mapping(self._json(raw).get("data"))
            except FeishuError as exc:
                if exc.code != "feishu_token_expired":
                    raise
                if refresh:
                    raise FeishuError("feishu_credentials", isolate=True) from None
                self._expires = 0
        raise AssertionError("unreachable")

    def get(self, scope: FeishuScope, path: str, **params: str | int) -> dict[str, Any]:
        return mapping(self._get(scope, path, params, limit=_MAX_JSON))

    def download(self, scope: FeishuScope, token: str, *, limit: int, parent: str = "") -> bytes:
        group = "medias" if parent else "files"
        params = {"extra": json.dumps({"drive_route_token": parent})} if parent else {}
        raw: bytes = self._get(
            scope,
            f"/drive/v1/{group}/{identifier(token)}/download",
            params,
            limit=limit,
            binary=True,
        )
        return raw
