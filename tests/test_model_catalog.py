from __future__ import annotations

import json
from typing import Any

import pytest

from zhrag.providers.model_catalog import load_model_catalog


def candidate(**overrides: Any) -> dict[str, Any]:
    return {
        "model": "synthetic-responses",
        "provider": "openai-responses",
        "base_url": "https://relay.invalid/v1",
        "key_env": "SYNTHETIC_API_KEY",
        **overrides,
    }


def environment(items: Any) -> dict[str, str]:
    return {"ATLAS_MODEL_CATALOG": json.dumps(items), "SYNTHETIC_API_KEY": "PRIVATE_KEY"}


def test_catalog_preserves_independent_config_and_explicit_null() -> None:
    result = load_model_catalog(
        environment([candidate(max_tokens=None, reasoning_effort="xhigh")]),
        default_max_output_tokens=4096,
        default_reasoning_effort="low",
    )
    assert len(result) == 1
    model = result[0]
    assert model.config.model == "synthetic-responses"
    assert model.config.provider == "openai-responses"
    assert model.config.api_key == "PRIVATE_KEY"
    assert model.config.endpoint == "https://relay.invalid/v1/responses"
    assert model.max_output_tokens is None
    assert model.reasoning_effort == "xhigh"


def test_omitted_options_inherit_but_null_reasoning_is_preserved() -> None:
    result = load_model_catalog(
        environment([candidate(), candidate(model="second", reasoning_effort=None)]),
        default_max_output_tokens=4096,
        default_reasoning_effort="low",
    )
    assert result[0].max_output_tokens == result[1].max_output_tokens == 4096
    assert result[0].reasoning_effort == "low"
    assert result[1].reasoning_effort is None


def test_chat_candidate_and_loopback_endpoint_are_supported() -> None:
    result = load_model_catalog(
        environment(
            [candidate(provider="openai-chat-completions", base_url="http://127.0.0.1:8001/v1")]
        )
    )
    assert result[0].config.endpoint == "http://127.0.0.1:8001/v1/chat/completions"


def test_explicit_response_model_is_preserved() -> None:
    result = load_model_catalog(environment([candidate(response_model="provider-synthetic")]))
    assert result[0].config.model == "synthetic-responses"
    assert result[0].config.response_model == "provider-synthetic"


@pytest.mark.parametrize("raw", [None, "", "  ", "[]"])
def test_empty_catalog_preserves_existing_choices(raw: str | None) -> None:
    assert load_model_catalog({} if raw is None else {"ATLAS_MODEL_CATALOG": raw}) == ()


@pytest.mark.parametrize(
    "items",
    [
        None,
        {},
        [None],
        [candidate(), candidate()],
        [candidate(model="")],
        [candidate(model=" synthetic")],
        [candidate(model="x" * 121)],
        [candidate(model=5)],
        [candidate(response_model=5)],
        [candidate(response_model="")],
        [candidate(response_model=" PRIVATE_RESPONSE_MODEL")],
        [candidate(provider="PRIVATE_PROVIDER")],
        [candidate(provider=[])],
        [candidate(base_url="http://PRIVATE_HOST.invalid/v1")],
        [candidate(base_url="https://user:PRIVATE_PASSWORD@relay.invalid/v1")],
        [candidate(base_url="https://relay.invalid/v1#PRIVATE_FRAGMENT")],
        [candidate(base_url="https://relay.invalid:bad/v1")],
        [candidate(base_url=None)],
        [candidate(base_url="https://relay.invalid/PRIVATE PATH")],
        [candidate(key_env="PRIVATE_UNKNOWN_KEY")],
        [candidate(key_env="PRIVATE_KEY=value")],
        [candidate(key_env=None)],
        [candidate(max_tokens=True)],
        [candidate(max_tokens=0)],
        [candidate(max_tokens=8193)],
        [candidate(max_tokens=1.5)],
        [candidate(reasoning_effort="PRIVATE_EFFORT")],
        [candidate(reasoning_effort=[])],
        [candidate(provider="openai-chat-completions", reasoning_effort="xhigh")],
        [candidate(api_key="PRIVATE_INLINE_KEY")],
    ],
)
def test_invalid_catalog_fails_without_echoing_values(items: Any) -> None:
    with pytest.raises(ValueError) as error:
        load_model_catalog(environment(items))
    assert "ATLAS_MODEL_CATALOG" in str(error.value)
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize(
    "raw",
    [
        "PRIVATE_MALFORMED_JSON",
        '[{"model":"PRIVATE_MODEL","model":"other"}]',
        '[{"max_tokens":NaN}]',
        '[{"max_tokens":Infinity}]',
        '[{"base_url":"https\\://relay\\.invalid/v1"}]',
    ],
)
def test_invalid_json_is_private(raw: str) -> None:
    with pytest.raises(ValueError, match="valid JSON array") as error:
        load_model_catalog({"ATLAS_MODEL_CATALOG": raw})
    assert "PRIVATE" not in str(error.value)
