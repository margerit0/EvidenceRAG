from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from test_answering_provider import Recorder
from test_streaming_provider import Connection, install
from zhrag.answering import GenerationError
from zhrag.generation_control import GenerationInterrupted, generation_control
from zhrag.providers.answering import ChatAnswerGenerator
from zhrag.providers.chat import ChatConfig
from zhrag.providers.responses import ResponsesClient, resolve_responses_url, responses_reply
from zhrag.providers.streaming import (
    ResponsesStreamCollector,
    StreamingTransport,
    StreamProtocolError,
)


def response(**overrides: Any) -> dict[str, Any]:
    return {
        "model": "synthetic",
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": [{"text": "PRIVATE_REASONING"}]},
            {
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": '{"合成":true}'}],
            },
        ],
        "usage": {
            "input_tokens": 10,
            "output_tokens": 20,
            "output_tokens_details": {"reasoning_tokens": 5},
        },
        **overrides,
    }


def generator(**kwargs: Any) -> ChatAnswerGenerator:
    return ChatAnswerGenerator(
        ChatConfig("PRIVATE_KEY", "https://relay.invalid/v1", "synthetic", "openai-responses"),
        max_retries=0,
        max_output_tokens=None,
        reasoning_effort="xhigh",
        **kwargs,
    )


def sse(kind: str, **values: Any) -> bytes:
    raw = json.dumps({"type": kind, **values}, ensure_ascii=False)
    return f"event: {kind}\ndata: {raw}\n\n".encode()


@pytest.mark.parametrize(
    "base, expected",
    [
        ("https://relay.invalid", "https://relay.invalid/v1/responses"),
        ("https://relay.invalid/v1/", "https://relay.invalid/v1/responses"),
        ("https://relay.invalid/prefix/v1", "https://relay.invalid/prefix/v1/responses"),
        ("https://relay.invalid/v1/responses", "https://relay.invalid/v1/responses"),
        ("https://relay.invalid/v1?q=1", "https://relay.invalid/v1/responses?q=1"),
    ],
)
def test_responses_endpoint_resolution(base: str, expected: str) -> None:
    assert resolve_responses_url(base) == expected


def test_responses_request_uses_xhigh_without_cap_and_does_not_store() -> None:
    recorder = Recorder(json.dumps(response()).encode())
    answerer = generator(transport=recorder)
    assert answerer.generate("synthetic system", "synthetic user") == '{"合成":true}'
    request = recorder.requests[0]
    assert request.full_url == "https://relay.invalid/v1/responses"
    assert request.get_header("Authorization") == "Bearer PRIVATE_KEY"
    assert json.loads(request.data or b"{}") == {
        "model": "synthetic",
        "instructions": "synthetic system",
        "input": "synthetic user",
        "store": False,
        "reasoning": {"effort": "xhigh"},
        "text": {"format": {"type": "json_object"}},
    }
    reply = responses_reply(response())
    assert (reply.prompt_tokens, reply.completion_tokens, reply.reasoning_tokens) == (10, 20, 5)


def test_output_cap_and_omitted_reasoning_use_responses_fields() -> None:
    recorder = Recorder(json.dumps(response()).encode())
    answerer = replace(generator(transport=recorder), max_output_tokens=4096, reasoning_effort=None)
    answerer.generate("system", "user")
    payload = json.loads(recorder.requests[0].data or b"{}")
    assert payload["max_output_tokens"] == 4096
    assert (
        not {"reasoning", "max_completion_tokens", "response_format", "messages"} & payload.keys()
    )


def test_fingerprint_binds_protocol_and_options_but_excludes_key() -> None:
    answerer = generator()
    rotated = replace(answerer, config=replace(answerer.config, api_key="rotated"))
    assert rotated.profile_fingerprint == answerer.profile_fingerprint
    assert (
        replace(answerer, reasoning_effort="high").profile_fingerprint
        != answerer.profile_fingerprint
    )
    assert (
        replace(answerer, max_output_tokens=4096).profile_fingerprint
        != answerer.profile_fingerprint
    )
    assert replace(answerer, stream=True).profile_fingerprint != answerer.profile_fingerprint
    chat = replace(
        answerer,
        config=replace(answerer.config, provider="openai-chat-completions"),
        reasoning_effort="high",
    )
    assert chat.profile_fingerprint != answerer.profile_fingerprint
    with pytest.raises(ValueError, match="reasoning_effort"):
        replace(chat, reasoning_effort="xhigh")


@pytest.mark.parametrize(
    "raw",
    [
        response(status="incomplete"),
        response(status="failed", error={"message": "PRIVATE_ERROR"}),
        response(model="other"),
        response(model=None),
        response(output=[]),
        response(output=[{"type": "reasoning", "summary": [{"text": "PRIVATE_REASONING"}]}]),
        response(output=[{"type": "function_call", "arguments": "PRIVATE_TOOL"}]),
        response(output=[None]),
        response(
            output=[
                {
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [{"type": "refusal", "refusal": "PRIVATE_REFUSAL"}],
                }
            ]
        ),
    ],
)
def test_invalid_responses_fail_without_retry_or_payload_disclosure(raw: dict[str, Any]) -> None:
    recorder = Recorder(json.dumps(raw).encode())
    with pytest.raises(GenerationError, match="generation_failed") as error:
        replace(generator(transport=recorder), max_retries=9).generate("system", "user")
    assert len(recorder.requests) == 1
    assert "PRIVATE" not in repr(error.value)


def test_ascii_model_case_is_accepted() -> None:
    recorder = Recorder(json.dumps(response(model="SyNtHeTiC")).encode())
    assert generator(transport=recorder).generate("system", "user") == '{"合成":true}'


@pytest.mark.parametrize("stream", [False, True])
def test_explicit_response_model_binds_identity_without_changing_request(
    monkeypatch: pytest.MonkeyPatch, stream: bool
) -> None:
    original = generator(stream=stream)
    configured = replace(
        original, config=replace(original.config, response_model="provider-synthetic")
    )
    assert configured.profile_fingerprint != original.profile_fingerprint
    if stream:
        conn = Connection(sse("response.completed", response=response(model="provider-synthetic")))
        install(monkeypatch, conn)
        assert configured.generate("system", "user") == '{"合成":true}'
        payload = json.loads(conn.calls[0]["body"])
    else:
        recorder = Recorder(json.dumps(response(model="provider-synthetic")).encode())
        assert replace(configured, transport=recorder).generate("system", "user") == '{"合成":true}'
        payload = json.loads(recorder.requests[0].data or b"{}")
    assert payload["model"] == "synthetic"
    wrong = Recorder(json.dumps(response(model="provider-synthetic-v2")).encode())
    with pytest.raises(GenerationError, match="generation_failed"):
        replace(configured, transport=wrong).generate("system", "user")


def test_stream_waits_for_completed_response_without_publishing_deltas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Connection(
        sse("response.created", response={"model": "synthetic", "status": "in_progress"})
        + sse("response.reasoning_summary_text.delta", delta="PRIVATE_REASONING")
        + sse("response.output_text.delta", delta="PRIVATE_PARTIAL")
        + sse("response.completed", response=response())
    )
    created = install(monkeypatch, conn)
    observed = []
    transport = StreamingTransport(provider="openai-responses", observe=observed.append)
    assert generator(stream=True, transport=transport).generate("system", "user") == '{"合成":true}'
    assert conn.closed and len(created) == 1
    assert "PRIVATE" not in repr(observed)
    request = conn.calls[0]
    assert request["args"] == ("POST", "/v1/responses")
    payload = json.loads(request["body"])
    assert payload["stream"] is True
    assert payload["reasoning"] == {"effort": "xhigh"}
    assert "stream_options" not in payload


def test_default_stream_transport_selects_responses_collector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = Connection(sse("response.completed", response=response()))
    install(monkeypatch, conn)
    assert generator(stream=True).generate("system", "user") == '{"合成":true}'


@pytest.mark.parametrize(
    "events",
    [
        sse("response.failed", response={"error": {"message": "PRIVATE_ERROR"}}),
        sse("response.incomplete", response=response(status="incomplete")),
        sse("response.created", response={"model": "other"}),
        sse("response.refusal.delta", delta="PRIVATE_REFUSAL"),
        sse("response.output_item.added", item={"type": "function_call"}),
        sse("response.completed", response=response(output=[])),
        sse("response.completed", response=response(model="other")),
        sse("response.output_text.delta", delta=5),
        b'event: error\ndata: {"message":"PRIVATE_ERROR"}\n\n',
        b'data: {"type":"response.created","type":"response.completed"}\n\n',
    ],
)
def test_stream_rejects_protocol_failures_safely(
    monkeypatch: pytest.MonkeyPatch, events: bytes
) -> None:
    conn = Connection(events)
    created = install(monkeypatch, conn)
    with pytest.raises(GenerationError, match="generation_failed") as error:
        replace(generator(stream=True), max_retries=9).generate("system", "user")
    assert "PRIVATE" not in repr(error.value)
    assert len(created) == 1 and conn.closed


def test_eof_after_text_delta_is_not_a_completed_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    conn = Connection(sse("response.output_text.delta", delta="PRIVATE_PARTIAL"))
    install(monkeypatch, conn)
    with pytest.raises(GenerationError, match="generation_failed"):
        generator(stream=True).generate("system", "user")
    assert conn.closed


@pytest.mark.parametrize("cancel", [True, False])
def test_responses_stream_obeys_cancel_and_original_deadline(
    monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    stopped, budget = [False], [10.0]
    conn = Connection(sse("response.completed", response=response()))

    def interrupt() -> None:
        stopped[0] = cancel
        budget[0] = 10.0 if cancel else 0.0

    conn.on_read = interrupt
    install(monkeypatch, conn)
    with (
        generation_control(lambda: stopped[0], lambda: budget[0]),
        pytest.raises(GenerationInterrupted) as error,
    ):
        generator(stream=True).generate("system", "user")
    assert error.value.code == ("cancelled" if cancel else "budget_exhausted")
    assert conn.closed


def test_collector_needs_completion_and_rejects_events_after_completion() -> None:
    collector = ResponsesStreamCollector("synthetic")
    with pytest.raises(StreamProtocolError, match="incomplete"):
        collector.response()
    event = json.dumps({"type": "response.completed", "response": response()})
    collector.feed(event)
    with pytest.raises(StreamProtocolError, match="after_finish"):
        collector.feed(event)


def test_responses_client_does_not_accept_chat_protocol() -> None:
    with pytest.raises(ValueError, match="responses provider"):
        ResponsesClient(ChatConfig("synthetic", "https://relay.invalid", "synthetic"))
