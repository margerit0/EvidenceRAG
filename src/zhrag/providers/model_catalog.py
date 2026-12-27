"""Validate local model candidates without exposing configuration values."""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from zhrag.providers.chat import REASONING_EFFORTS, ChatConfig
from zhrag.providers.responses import RESPONSES_REASONING_EFFORTS

CATALOG_ENV = "ATLAS_MODEL_CATALOG"
_FIELDS = frozenset(
    {"model", "provider", "base_url", "key_env", "max_tokens", "reasoning_effort", "response_model"}
)


@dataclass(frozen=True, slots=True)
class AgentModelCandidate:
    config: ChatConfig
    max_output_tokens: int | None
    reasoning_effort: str | None


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate catalog field")
        result[key] = value
    return result


def _constant(_value: str) -> None:
    raise ValueError("invalid catalog constant")


def _valid_endpoint(value: object) -> bool:
    if not isinstance(value, str) or not value or any(char.isspace() for char in value):
        return False
    try:
        parts = urllib.parse.urlsplit(value)
        _ = parts.port
        return (
            parts.scheme in {"https", "http"}
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
            and not parts.fragment
            and (parts.scheme == "https" or parts.hostname in {"localhost", "127.0.0.1", "::1"})
        )
    except ValueError:
        return False


def _candidate(
    item: object,
    prefix: str,
    env: Mapping[str, str],
    max_output_tokens: int | None,
    reasoning_effort: str | None,
) -> AgentModelCandidate:
    if not isinstance(item, dict) or set(item) - _FIELDS:
        raise ValueError(f"{prefix} has invalid fields")
    model = item.get("model")
    if (
        not isinstance(model, str)
        or not model.strip()
        or model != model.strip()
        or len(model) > 120
    ):
        raise ValueError(f"{prefix} has an invalid model ID")
    response_model = item.get("response_model")
    if response_model is not None and (
        not isinstance(response_model, str)
        or not response_model.strip()
        or response_model != response_model.strip()
        or len(response_model) > 120
    ):
        raise ValueError(f"{prefix} has an invalid response_model")
    provider = item.get("provider")
    if provider not in ("openai-chat-completions", "openai-responses"):
        raise ValueError(f"{prefix} has an unsupported provider")
    base_url = item.get("base_url")
    if not isinstance(base_url, str) or not _valid_endpoint(base_url):
        raise ValueError(f"{prefix} has an invalid base_url")
    key_env = item.get("key_env")
    if (
        not isinstance(key_env, str)
        or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env) is None
        or not env.get(key_env, "").strip()
    ):
        raise ValueError(f"{prefix} has an invalid or missing key_env credential")
    max_tokens = item.get("max_tokens", max_output_tokens)
    if max_tokens is not None and (type(max_tokens) is not int or not 1 <= max_tokens <= 8192):
        raise ValueError(f"{prefix} has invalid max_tokens")
    effort = item.get("reasoning_effort", reasoning_effort)
    allowed = RESPONSES_REASONING_EFFORTS if provider == "openai-responses" else REASONING_EFFORTS
    if effort is not None and (not isinstance(effort, str) or effort not in allowed):
        raise ValueError(f"{prefix} has invalid reasoning_effort")
    return AgentModelCandidate(
        ChatConfig(env[key_env], base_url.rstrip("/"), model, provider, response_model),
        max_tokens,
        effort,
    )


def load_model_catalog(
    env: Mapping[str, str],
    *,
    default_max_output_tokens: int | None = 2048,
    default_reasoning_effort: str | None = None,
) -> tuple[AgentModelCandidate, ...]:
    raw = env.get(CATALOG_ENV, "").strip()
    if not raw:
        return ()
    try:
        catalog = json.loads(raw, object_pairs_hook=_unique, parse_constant=_constant)
    except (ValueError, RecursionError):
        raise ValueError("ATLAS_MODEL_CATALOG must be a valid JSON array") from None
    if not isinstance(catalog, list):
        raise ValueError("ATLAS_MODEL_CATALOG must be a JSON array")
    candidates = []
    names: set[str] = set()
    for index, item in enumerate(catalog):
        prefix = f"ATLAS_MODEL_CATALOG entry {index + 1}"
        candidate = _candidate(
            item, prefix, env, default_max_output_tokens, default_reasoning_effort
        )
        model = candidate.config.model
        if model in names:
            raise ValueError(f"{prefix} has a duplicate model ID")
        names.add(model)
        candidates.append(candidate)
    return tuple(candidates)
