"""Responses protocol adapter; only complete assistant text is accepted."""

from __future__ import annotations

import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from zhrag.providers.chat import ChatClient, ChatReply, _int_field

RESPONSES_CONTRACT = "responses-text-json-no-store-v1"
RESPONSES_REASONING_EFFORTS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh"})


def resolve_responses_url(base_url: str) -> str:
    """Resolve a Responses endpoint while retaining query parameters."""
    parts = urllib.parse.urlsplit(base_url)
    path = parts.path.rstrip("/")
    if path.endswith("/responses"):
        endpoint_path = path
    elif path.endswith("/v1"):
        endpoint_path = f"{path}/responses"
    else:
        endpoint_path = f"{path}/v1/responses"
    return urllib.parse.urlunsplit(parts._replace(path=endpoint_path))


def responses_reply(raw: Mapping[str, Any]) -> ChatReply:
    """Reject partial, refused, nontext or reasoning-only Responses output."""
    if raw.get("status") != "completed" or raw.get("error") is not None:
        raise ValueError("responses completion is not successful")
    model = raw.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("responses completion omitted the served model")
    output = raw.get("output")
    if not isinstance(output, list):
        raise ValueError("responses completion omitted output")
    parts: list[str] = []
    for item in output:
        if not isinstance(item, dict):
            raise ValueError("invalid responses output item")
        if item.get("type") == "reasoning":
            continue
        if (
            item.get("type") != "message"
            or item.get("role") != "assistant"
            or item.get("status") != "completed"
            or not isinstance(item.get("content"), list)
        ):
            raise ValueError("responses output is not a completed assistant message")
        for content in item["content"]:
            if (
                not isinstance(content, dict)
                or content.get("type") != "output_text"
                or not isinstance(content.get("text"), str)
            ):
                raise ValueError("responses output contains unsupported content")
            parts.append(content["text"])
    text = "".join(parts)
    if not text.strip():
        raise ValueError("responses completion returned empty content")
    usage = raw.get("usage")
    usage = usage if isinstance(usage, Mapping) else {}
    details = usage.get("output_tokens_details")
    details = details if isinstance(details, Mapping) else {}
    return ChatReply(
        content=text,
        model=model,
        prompt_tokens=_int_field(usage, "input_tokens"),
        completion_tokens=_int_field(usage, "output_tokens"),
        reasoning_tokens=_int_field(details, "reasoning_tokens"),
    )


@dataclass(frozen=True, slots=True)
class ResponsesClient(ChatClient):
    """Use the shared HTTP boundary with the Responses wire format."""

    def __post_init__(self) -> None:
        if self.config.provider != "openai-responses":
            raise ValueError("responses client requires the responses provider")
        if (
            self.reasoning_effort is not None
            and self.reasoning_effort not in RESPONSES_REASONING_EFFORTS
        ):
            raise ValueError("invalid responses reasoning_effort")

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_object: bool = True,
        max_output_tokens: int | None = None,
        stream: bool = False,
    ) -> ChatReply:
        if not isinstance(system, str) or not system.strip():
            raise ValueError("system message must be a non-empty string")
        if not isinstance(user, str) or not user.strip():
            raise ValueError("user message must be a non-empty string")
        if max_output_tokens is not None and (
            type(max_output_tokens) is not int or max_output_tokens < 1
        ):
            raise ValueError("max_output_tokens must be a positive integer or None")
        payload: dict[str, Any] = {
            "model": self.config.model,
            "instructions": system,
            "input": user,
            "store": False,
        }
        if self.reasoning_effort is not None:
            payload["reasoning"] = {"effort": self.reasoning_effort}
        if json_object:
            payload["text"] = {"format": {"type": "json_object"}}
        if max_output_tokens is not None:
            payload["max_output_tokens"] = max_output_tokens
        if stream:
            payload["stream"] = True
        return responses_reply(self._client().post(payload))
