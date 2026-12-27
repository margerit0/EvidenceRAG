"""Strict bounded SSE assembly; only complete final content leaves the transport."""

from __future__ import annotations

import http.client
import json
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from zhrag.generation_control import remaining_seconds
from zhrag.providers.direct import DirectTransport
from zhrag.providers.model_identity import model_names_match
from zhrag.providers.responses import responses_reply

STREAM_CONTRACT = "chat-sse-direct-v2"
RESPONSES_STREAM_CONTRACT = "responses-sse-direct-completed-v1"
STREAM_MAX_SECONDS = 600.0
MAX_LINE_BYTES = 65_536


class StreamProtocolError(ValueError):
    """Fixed diagnostics, never response fragments or arbitrary provider messages."""

    def __init__(self, reason: str) -> None:
        allowed = {
            "json",
            "object",
            "error_event",
            "model",
            "choices",
            "delta",
            "nontext",
            "unsupported_delta",
            "finish",
            "after_finish",
            "incomplete",
            "empty",
            "content_type",
            "size",
            "encoding",
            "event_type",
        }
        if reason not in allowed:
            raise ValueError("invalid stream diagnostic")
        self.reason = reason
        super().__init__(f"stream_{reason}")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise StreamProtocolError("json")
        result[key] = value
    return result


def _constant(_value: str) -> None:
    raise StreamProtocolError("json")


@dataclass
class StreamCollector:
    model: str
    parts: list[str] = field(default_factory=list)
    served_model: str | None = None
    stopped: bool = False
    done: bool = False
    usage: dict[str, object] = field(default_factory=dict)

    def feed(self, data: str, *, event_type: str = "message") -> dict[str, int | str]:
        if event_type not in {"message", ""}:
            raise StreamProtocolError("error_event" if event_type == "error" else "event_type")
        if self.done:
            raise StreamProtocolError("after_finish")
        if data == "[DONE]":
            if not self.stopped:
                raise StreamProtocolError("incomplete")
            self.done = True
            return {"event": "done", "content_chars": 0, "reasoning_chars": 0}
        try:
            obj = json.loads(data, object_pairs_hook=_unique, parse_constant=_constant)
        except (ValueError, RecursionError):
            raise StreamProtocolError("json") from None
        if not isinstance(obj, dict):
            raise StreamProtocolError("object")
        if obj.get("error") is not None:
            raise StreamProtocolError("error_event")
        if obj.get("model") is not None:
            if not model_names_match(self.model, obj["model"]):
                raise StreamProtocolError("model")
            if self.served_model is None:
                self.served_model = obj["model"]
        self._usage(obj.get("usage"))
        choices = obj.get("choices", [])
        if not isinstance(choices, list) or len(choices) > 1:
            raise StreamProtocolError("choices")
        event: dict[str, int | str] = {"event": "chunk", "content_chars": 0, "reasoning_chars": 0}
        if choices:
            self._choice(choices[0], event)
        return event

    def _usage(self, value: object) -> None:
        if not isinstance(value, dict):
            return
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            number = value.get(key)
            if type(number) is int and number >= 0:
                self.usage[key] = number
        details = value.get("completion_tokens_details")
        if isinstance(details, dict):
            number = details.get("reasoning_tokens")
            if type(number) is int and number >= 0:
                self.usage["completion_tokens_details"] = {"reasoning_tokens": number}

    def _choice(self, choice: object, event: dict[str, int | str]) -> None:
        if (
            not isinstance(choice, dict)
            or type(choice.get("index")) is not int
            or choice["index"] != 0
        ):
            raise StreamProtocolError("choices")
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            raise StreamProtocolError("delta")
        if any(delta.get(key) for key in ("refusal", "tool_calls", "function_call")):
            raise StreamProtocolError("unsupported_delta")
        content = delta.get("content")
        reasoning = delta.get("reasoning_content", delta.get("reasoning"))
        if any(value is not None and not isinstance(value, str) for value in (content, reasoning)):
            raise StreamProtocolError("nontext")
        content, reasoning = content or "", reasoning or ""
        if self.stopped and (content or reasoning or choice.get("finish_reason") is not None):
            raise StreamProtocolError("after_finish")
        self.parts.append(content)
        event.update(content_chars=len(content), reasoning_chars=len(reasoning))
        finish = choice.get("finish_reason")
        if finish is not None:
            if finish != "stop":
                raise StreamProtocolError("finish")
            self.stopped = True
            event["finish_reason"] = "stop"

    def response(self) -> bytes:
        if not self.done or not self.stopped or self.served_model is None:
            raise StreamProtocolError("incomplete")
        content = "".join(self.parts)
        if not content.strip():
            raise StreamProtocolError("empty")
        return json.dumps(
            {
                "model": self.served_model,
                "usage": self.usage,
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
            },
            ensure_ascii=False,
        ).encode("utf-8")


_RESPONSES_EVENTS = frozenset(
    {
        "response.created",
        "response.in_progress",
        "response.output_item.added",
        "response.output_item.done",
        "response.content_part.added",
        "response.content_part.done",
        "response.output_text.delta",
        "response.output_text.done",
        "response.reasoning_text.delta",
        "response.reasoning_text.done",
        "response.reasoning_summary_text.delta",
        "response.reasoning_summary_text.done",
        "response.reasoning_summary_part.added",
        "response.reasoning_summary_part.done",
        "response.refusal.delta",
        "response.refusal.done",
        "response.completed",
        "response.incomplete",
        "response.failed",
        "error",
    }
)


@dataclass
class ResponsesStreamCollector:
    """Wait for an authoritative completed response; never publish deltas."""

    model: str
    done: bool = False
    completed_response: dict[str, Any] | None = None

    def feed(self, data: str, *, event_type: str = "message") -> dict[str, int | str]:
        if self.done:
            raise StreamProtocolError("after_finish")
        try:
            obj = json.loads(data, object_pairs_hook=_unique, parse_constant=_constant)
        except (ValueError, RecursionError):
            raise StreamProtocolError("json") from None
        if not isinstance(obj, dict):
            raise StreamProtocolError("object")
        kind = self._check_event(obj, event_type)
        response = obj.get("response")
        if kind == "response.completed":
            if not isinstance(response, dict):
                raise StreamProtocolError("incomplete")
            try:
                reply = responses_reply(response)
            except ValueError:
                raise StreamProtocolError("finish") from None
            if not model_names_match(self.model, reply.model):
                raise StreamProtocolError("model")
            self.completed_response = response
            self.done = True
        return {"event": "done" if self.done else "chunk", "content_chars": 0, "reasoning_chars": 0}

    def _check_event(self, obj: dict[str, Any], event_type: str) -> str:
        kind = obj.get("type")
        if not isinstance(kind, str) or kind not in _RESPONSES_EVENTS:
            raise StreamProtocolError("event_type")
        if event_type not in {"message", "", kind}:
            raise StreamProtocolError("event_type")
        if kind in {"error", "response.failed", "response.incomplete"} or obj.get("error"):
            raise StreamProtocolError("error_event")
        if kind.startswith("response.refusal."):
            raise StreamProtocolError("unsupported_delta")
        response = obj.get("response")
        if (
            isinstance(response, dict)
            and response.get("model") is not None
            and not model_names_match(self.model, response["model"])
        ):
            raise StreamProtocolError("model")
        item = obj.get("item")
        if kind.startswith("response.output_item.") and (
            not isinstance(item, dict) or item.get("type") not in {"message", "reasoning"}
        ):
            raise StreamProtocolError("unsupported_delta")
        part = obj.get("part")
        if kind.startswith("response.content_part.") and (
            not isinstance(part, dict) or part.get("type") != "output_text"
        ):
            raise StreamProtocolError("unsupported_delta")
        if kind.endswith(".delta") and not isinstance(obj.get("delta"), str):
            raise StreamProtocolError("nontext")
        return kind

    def response(self) -> bytes:
        if not self.done or self.completed_response is None:
            raise StreamProtocolError("incomplete")
        return json.dumps(self.completed_response, ensure_ascii=False).encode("utf-8")


@dataclass(frozen=True)
class StreamingTransport:
    timeout_seconds: float = 60.0
    max_response_bytes: int = 256 * 1024
    clock: Callable[[], float] = time.monotonic
    observe: Callable[[dict[str, int | float | str]], None] = lambda _event: None
    provider: str = "openai-chat-completions"
    response_model: str | None = None

    def __post_init__(self) -> None:
        if self.provider not in {"openai-chat-completions", "openai-responses"}:
            raise ValueError("unsupported stream provider")
        DirectTransport(self.timeout_seconds, self.max_response_bytes)
        if self.max_response_bytes > 256 * 1024:
            raise ValueError("stream response size exceeds limit")

    def __call__(self, request: urllib.request.Request) -> bytes:
        parts = urlsplit(request.full_url)
        if (
            parts.scheme not in {"https", "http"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.fragment
            or (parts.scheme == "http" and parts.hostname not in {"localhost", "127.0.0.1", "::1"})
        ):
            raise ValueError("invalid stream endpoint")
        if not isinstance(request.data, bytes):
            raise ValueError("stream request bytes required")
        payload = json.loads(request.data)
        if payload.get("stream") is not True or not isinstance(payload.get("model"), str):
            raise ValueError("stream request required")
        started = self.clock()

        def timeout() -> float:
            remaining = min(STREAM_MAX_SECONDS - (self.clock() - started), remaining_seconds())
            if remaining <= 0:
                raise TimeoutError("stream deadline")
            return min(self.timeout_seconds, remaining)

        connection: http.client.HTTPConnection
        if parts.scheme == "https":
            connection = http.client.HTTPSConnection(
                parts.hostname,
                parts.port or 443,
                timeout=timeout(),
                context=ssl.create_default_context(),
            )
        else:
            connection = http.client.HTTPConnection(
                parts.hostname, parts.port or 80, timeout=timeout()
            )
        response = None
        try:
            connection.request(
                request.get_method(),
                (parts.path or "/") + (f"?{parts.query}" if parts.query else ""),
                body=request.data,
                headers={**dict(request.header_items()), "Accept": "text/event-stream"},
            )
            response = connection.getresponse()
            self.observe(
                {"event": "headers", "status": response.status, "seconds": self.clock() - started}
            )
            if not 200 <= response.status < 300:
                raise urllib.error.HTTPError(
                    request.full_url, response.status, "stream HTTP error", response.headers, None
                )
            if "text/event-stream" not in (response.getheader("Content-Type") or "").lower():
                raise StreamProtocolError("content_type")
            collector = (
                ResponsesStreamCollector(self.response_model or payload["model"])
                if self.provider == "openai-responses"
                else StreamCollector(self.response_model or payload["model"])
            )
            self._read(response, connection, collector, timeout, started)
            return collector.response()
        finally:
            if response is not None:
                response.close()
            connection.close()

    def _read(
        self,
        response: http.client.HTTPResponse,
        connection: http.client.HTTPConnection,
        collector: StreamCollector | ResponsesStreamCollector,
        timeout: Callable[[], float],
        started: float,
    ) -> None:
        size, lines, event_type = 0, [], "message"
        while not collector.done:
            seconds = timeout()
            if connection.sock is not None:
                connection.sock.settimeout(seconds)
            line = response.readline(min(self.max_response_bytes - size + 1, MAX_LINE_BYTES + 1))
            timeout()
            size += len(line)
            if size > self.max_response_bytes or len(line) > MAX_LINE_BYTES:
                raise StreamProtocolError("size")
            if not line:
                raise http.client.IncompleteRead(b"")
            try:
                text = line.decode("utf-8").rstrip("\r\n")
            except UnicodeError:
                raise StreamProtocolError("encoding") from None
            if text.startswith("data:"):
                lines.append(text[5:].removeprefix(" "))
            elif text.startswith("event:"):
                event_type = text[6:].strip()
            elif not text:
                if lines:
                    event = collector.feed("\n".join(lines), event_type=event_type)
                    self.observe({**event, "seconds": self.clock() - started, "bytes": size})
                lines, event_type = [], "message"
