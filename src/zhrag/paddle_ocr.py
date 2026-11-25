"""AI Studio asynchronous PaddleOCR-VL image parsing."""

from __future__ import annotations

import json
import re
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from zhrag.directory_parsers import Block, ParsedFile
from zhrag.library_imports import ImportErrorResponse

JOBS_URL = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
DEFAULT_MODEL = "PaddleOCR-VL-1.6"
_ERRORS = {401: "paddle_credentials", 403: "paddle_credentials", 429: "paddle_quota"}


def _data(raw: bytes) -> Any:
    response = json.loads(raw)
    code = response.get("errorCode") if isinstance(response, dict) else None
    if type(code) is int and code in _ERRORS:
        raise ImportErrorResponse(_ERRORS[code])
    if code not in (0, None):
        raise ValueError("unexpected AI Studio response")
    return response["data"]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args: object, **_kwargs: object) -> None:
        return None


class PaddleOCR:
    def __init__(
        self, token: str, *, model: str = DEFAULT_MODEL, timeout: int = 30, url: str = JOBS_URL
    ):
        self.token = token
        self.model = model
        self.timeout = timeout
        self.url = url
        self.http = build_opener(_NoRedirect())

    def _read(self, request: Request, *, submitting: bool = False) -> bytes:
        try:
            with self.http.open(request, timeout=self.timeout) as response:
                raw: bytes = response.read(8 * 1024**2 + 1)
        except HTTPError as exc:
            exc.close()
            if request.has_header("Authorization") and exc.code in _ERRORS:
                raise ImportErrorResponse(_ERRORS[exc.code]) from None
            if submitting and exc.code in {400, 413, 415, 422}:
                raise ImportErrorResponse("paddle_rejected") from None
            code = "paddle_submission_unknown" if submitting else "paddle_request_failed"
            raise ImportErrorResponse(code) from None
        except (OSError, URLError, HTTPException):
            code = "paddle_submission_unknown" if submitting else "paddle_request_failed"
            raise ImportErrorResponse(code) from None
        if len(raw) > 8 * 1024**2:
            code = "paddle_submission_unknown" if submitting else "paddle_result_too_large"
            raise ImportErrorResponse(code)
        return raw

    def submit(self, suffix: str, raw: bytes) -> str:
        boundary = uuid4().hex
        body = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n'
                f"{self.model}\r\n"
                f'--{boundary}\r\nContent-Disposition: form-data; name="optionalPayload"\r\n\r\n'
                '{"useDocOrientationClassify":false,"useDocUnwarping":false}\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="original{suffix}"\r\nContent-Type: application/octet-stream\r\n\r\n'
            ).encode()
            + raw
            + f"\r\n--{boundary}--\r\n".encode()
        )
        response = self._read(
            Request(
                self.url,
                body,
                {
                    "Authorization": f"bearer {self.token}",
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "User-Agent": "EvidenceRAG/1",
                },
            ),
            submitting=True,
        )
        try:
            job = _data(response)["jobId"]
            if isinstance(job, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", job):
                return job
        except (ValueError, KeyError, TypeError):
            pass
        raise ImportErrorResponse("paddle_submission_unknown")

    def poll(self, job: str) -> ParsedFile | None:
        response = self._read(
            Request(
                f"{self.url}/{quote(job, safe='')}",
                headers={"Authorization": f"bearer {self.token}", "User-Agent": "EvidenceRAG/1"},
            )
        )
        try:
            data = _data(response)
            state = data["state"].lower()
            if state == "failed":
                raise ImportErrorResponse("paddle_job_failed")
            if state in {"pending", "running", "queued", "processing"}:
                return None
            if state != "done":
                raise ValueError
            url = data["resultUrl"]["jsonUrl"]
            remote = urlsplit(url)
            loopback = urlsplit(self.url).scheme == "http" and remote.hostname == "127.0.0.1"
            host = remote.hostname or ""
            trusted = host == "paddleocr.aistudio-app.com" or host.endswith(".bcebos.com")
            if not ((remote.scheme == "https" and trusted) or loopback):
                raise ValueError
            if remote.username or remote.password:
                raise ValueError
            return self._result(self._read(Request(url, headers={"User-Agent": "EvidenceRAG/1"})))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ImportErrorResponse("paddle_invalid_result") from None

    def _result(self, raw: bytes) -> ParsedFile:
        blocks = []
        warnings = []
        page = 0
        for line in raw.splitlines():
            if not line.strip():
                continue
            for item in json.loads(line)["result"]["layoutParsingResults"]:
                page += 1
                markdown = item["markdown"]["text"].strip()
                if not markdown:
                    warnings.append(f"图像第 {page} 页没有提取到可用文字，需复核")
                    continue
                label = f"图像第 {page} 页"
                layout = (item.get("prunedResult") or {}).get("parsing_res_list") or []
                regions = tuple(
                    {"page": page, "bbox": region["block_bbox"]}
                    for region in layout
                    if isinstance(region, dict)
                    and isinstance(region.get("block_bbox"), list)
                    and len(region["block_bbox"]) == 4
                    and all(type(value) in (float, int) for value in region["block_bbox"])
                )
                blocks.append(Block(label, markdown, (page,), regions))
        return ParsedFile(f"aistudio-{self.model}", tuple(blocks), tuple(warnings))
