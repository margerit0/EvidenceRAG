"""Read selected GitHub Git objects using a repository-scoped installation token."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

_API = "https://api.github.com"
_API_VERSION = "2026-03-10"
_SHA = re.compile(r"[a-f0-9]{40}")
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
_MAX_RESPONSE = 24 * 1024 * 1024
_MAX_ENTRIES = 100_000


class GitHubError(Exception):
    def __init__(self, code: str, *, isolate: bool = False, retry: int = 60):
        super().__init__(code)
        self.code, self.isolate, self.retry = code, isolate, retry


def _path(value: str) -> bool:
    return all(part not in {"", ".", ".."} for part in value.split("/")) and not any(
        ord(char) < 32 or char in "\\\x7f" for char in value
    )


@dataclass(frozen=True, slots=True)
class GitHubScope:
    installation: int
    repository_id: int
    owner: str
    repository: str
    branch: str
    directory: str

    def __post_init__(self) -> None:
        if (
            min(self.installation, self.repository_id) <= 0
            or not _REPO.fullmatch(self.owner)
            or not _REPO.fullmatch(self.repository)
            or not _path(self.branch)
            or any(char in self.branch for char in " ~^:?*[")
            or any(
                part.startswith(".") or part.endswith((".", ".lock"))
                for part in self.branch.split("/")
            )
            or ".." in self.branch
            or "@{" in self.branch
            or self.branch == "@"
            or len(self.branch.encode()) > 255
            or (self.directory and not _path(self.directory))
            or len(self.directory.encode()) > 512
        ):
            raise ValueError("invalid_github_scope")

    @property
    def endpoint(self) -> str:
        return f"/repos/{self.owner}/{self.repository}"

    def permalink(self, commit: str, path: str) -> str:
        return f"https://github.com/{self.owner}/{self.repository}/blob/{commit}/{quote(path)}"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(  # noqa: PLR0917 - urllib callback signature
        self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


def _failure(status: int, headers: Mapping[str, str], *, token: bool) -> GitHubError:
    remaining, retry = headers.get("X-RateLimit-Remaining"), headers.get("Retry-After")
    if status == 429 or (status == 403 and (remaining == "0" or retry is not None)):
        seconds = 60
        try:
            if retry is not None:
                seconds = int(retry)
            elif remaining == "0":
                seconds = int(headers.get("X-RateLimit-Reset", "0")) - int(time.time())
        except ValueError:
            pass
        return GitHubError("github_rate_limited", retry=max(1, min(seconds, 3600)))
    if status in {301, 302, 307, 308, 401, 403, 404, 410} or (token and status == 422):
        code = "github_credentials" if status == 401 else "github_access_unverified"
        return GitHubError(code, isolate=True)
    return GitHubError("github_request_failed")


def _request(path: str, bearer: str, body: dict[str, Any] | None) -> dict[str, Any]:
    request = Request(
        _API + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {bearer}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "EvidenceRAG-GitHub-Intake",
            "X-GitHub-Api-Version": _API_VERSION,
        },
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=20) as response:
            raw = response.read(_MAX_RESPONSE + 1)
        if len(raw) > _MAX_RESPONSE:
            raise GitHubError("github_response_limit")
        result = json.loads(raw)
    except HTTPError as exc:
        exc.close()
        headers = {
            key: adjusted
            for key in ("X-RateLimit-Remaining", "Retry-After", "X-RateLimit-Reset")
            if (adjusted := exc.headers.get(key)) is not None
        }
        raise _failure(exc.code, headers, token=body is not None) from None
    except (URLError, OSError):
        raise GitHubError("github_network") from None
    except (ValueError, UnicodeError):
        raise GitHubError("github_invalid_response") from None
    if not isinstance(result, dict):
        raise GitHubError("github_invalid_response")
    return result


def _b64(raw: bytes) -> bytes:
    return base64.urlsafe_b64encode(raw).rstrip(b"=")


def _app_jwt(app_id: str, key_path: str, openssl: str) -> str:
    now = int(time.time())
    claims = json.dumps({"iat": now - 60, "exp": now + 480, "iss": app_id}).encode()
    message = _b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + _b64(claims)
    try:
        signature = subprocess.run(
            [openssl, "dgst", "-sha256", "-sign", key_path, "-passin", "pass:"],
            input=message,
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise GitHubError("github_credentials", isolate=True) from None
    return (message + b"." + _b64(signature)).decode("ascii")


def sha(value: Any) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise GitHubError("github_invalid_response")
    return value


type Transport = Callable[[str, str, dict[str, Any] | None], dict[str, Any]]


class GitHubApp:
    def __init__(self, jwt: Callable[[], str], *, transport: Transport = _request):
        self._jwt, self._request = jwt, transport
        self._tokens: dict[tuple[int, int], tuple[str, float]] = {}

    @classmethod
    def from_environment(cls) -> GitHubApp:
        def jwt() -> str:
            app_id = os.environ.get("ZHRAG_GITHUB_APP_ID")
            key_path = os.environ.get("ZHRAG_GITHUB_PRIVATE_KEY_FILE")
            if not app_id or not key_path:
                raise GitHubError("github_credentials", isolate=True)
            return _app_jwt(app_id, key_path, os.environ.get("ZHRAG_GITHUB_OPENSSL", "openssl"))

        return cls(jwt)

    def _token(self, scope: GitHubScope) -> str:
        key = scope.installation, scope.repository_id
        former = self._tokens.get(key)
        if former and former[1] > time.time() + 60:
            return former[0]
        result = self._request(
            f"/app/installations/{scope.installation}/access_tokens",
            self._jwt(),
            {"repository_ids": [scope.repository_id], "permissions": {"contents": "read"}},
        )
        token = result.get("token")
        permissions = result.get("permissions")
        repositories = result.get("repositories")
        if (
            not isinstance(token, str)
            or not token
            or not isinstance(permissions, dict)
            or permissions.get("contents") != "read"
            or any(value != "read" for value in permissions.values())
            or not isinstance(repositories, list)
            or len(repositories) != 1
            or not isinstance(repositories[0], dict)
            or repositories[0].get("id") != scope.repository_id
        ):
            raise GitHubError("github_token_scope", isolate=True)
        try:
            expires = datetime.fromisoformat(result["expires_at"])
            if expires.tzinfo is None or expires.timestamp() <= time.time():
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise GitHubError("github_invalid_response") from None
        self._tokens[key] = token, expires.timestamp()
        return token

    def _get(self, scope: GitHubScope, subpath: str) -> dict[str, Any]:
        token = self._token(scope)
        try:
            return self._request(scope.endpoint + subpath, token, None)
        except GitHubError as exc:
            if exc.isolate:
                self._tokens.pop((scope.installation, scope.repository_id), None)
            if exc.code != "github_credentials":
                raise
        return self._request(scope.endpoint + subpath, self._token(scope), None)

    def head(self, scope: GitHubScope) -> str:
        # Recheck current installation access even if the former token has not expired.
        self._tokens.pop((scope.installation, scope.repository_id), None)
        if self._get(scope, "").get("id") != scope.repository_id:
            raise GitHubError("github_repository_changed", isolate=True)
        ref = f"refs/heads/{scope.branch}"
        result = self._get(scope, f"/git/ref/heads/{quote(scope.branch)}")
        obj = result.get("object")
        if result.get("ref") != ref or not isinstance(obj, dict) or obj.get("type") != "commit":
            raise GitHubError("github_access_unverified", isolate=True)
        return sha(obj.get("sha"))

    def blob(self, scope: GitHubScope, blob: str, size: int) -> bytes:
        result = self._get(scope, f"/git/blobs/{sha(blob)}")
        try:
            if result.get("encoding") != "base64" or result.get("sha") != blob:
                raise ValueError
            value = base64.b64decode("".join(result["content"].split()), validate=True)
            header = f"blob {len(value)}\0".encode()
            if (
                len(value) != size
                or hashlib.sha1(header + value, usedforsecurity=False).hexdigest() != blob
            ):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError):
            raise GitHubError("github_blob_integrity") from None
        return value

    def tree(
        self, scope: GitHubScope, commit: str, heartbeat: Callable[[], None]
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        result = self._get(scope, f"/git/commits/{sha(commit)}")
        root = result.get("tree")
        if result.get("sha") != commit or not isinstance(root, dict):
            raise GitHubError("github_invalid_response")
        tree = sha(root.get("sha"))
        for part in scope.directory.split("/") if scope.directory else ():
            _, entries = self._tree(scope, tree, heartbeat)
            child = next((entry for entry in entries if entry["path"] == part), None)
            if child is None or child["type"] != "tree":
                return
            tree = child["sha"]

        truncated, entries = self._tree(scope, tree, heartbeat, recursive=True)
        if not truncated:
            for entry in entries:
                yield entry["path"], entry
            return
        pending = [("", tree)]
        seen = 0
        while pending:
            prefix, tree = pending.pop()
            _, entries = self._tree(scope, tree, heartbeat)
            seen += len(entries)
            if seen > _MAX_ENTRIES:
                raise GitHubError("github_tree_limit")
            for entry in entries:
                path = prefix + entry["path"]
                if entry["type"] == "tree":
                    pending.append((path + "/", entry["sha"]))
                else:
                    yield path, entry

    def _tree(
        self,
        scope: GitHubScope,
        tree: str,
        heartbeat: Callable[[], None],
        *,
        recursive: bool = False,
    ) -> tuple[bool, list[dict[str, Any]]]:
        heartbeat()
        query = "?recursive=1" if recursive else ""
        result = self._get(scope, f"/git/trees/{tree}{query}")
        entries, truncated = result.get("tree"), result.get("truncated")
        if (
            result.get("sha") != tree
            or not isinstance(entries, list)
            or type(truncated) is not bool
        ):
            raise GitHubError("github_invalid_response")
        if truncated:
            if recursive:
                return True, []
            raise GitHubError("github_tree_incomplete")
        if len(entries) > _MAX_ENTRIES:
            raise GitHubError("github_tree_limit")
        paths = set()
        for entry in entries:
            path = entry.get("path") if isinstance(entry, dict) else None
            if (
                not isinstance(path, str)
                or not _path(path)
                or path in paths
                or (not recursive and "/" in path)
                or (entry.get("mode"), entry.get("type"))
                not in {
                    ("040000", "tree"),
                    ("100644", "blob"),
                    ("100755", "blob"),
                    ("120000", "blob"),
                    ("160000", "commit"),
                }
            ):
                raise GitHubError("github_invalid_response")
            sha(entry.get("sha"))
            paths.add(path)
        return False, entries
