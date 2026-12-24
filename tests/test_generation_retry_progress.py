from __future__ import annotations

import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from test_answering_provider import Recorder, body, generator, http_error
from zhrag.answering import GenerationError
from zhrag.generation_control import GenerationInterrupted, generation_control
from zhrag.generation_progress import (
    GenerationRetry,
    emit_generation_retry,
    observe_generation_retries,
)


@pytest.mark.parametrize("stream", [False, True])
def test_retry_observations_match_actual_requests_without_exposing_errors(stream: bool) -> None:
    requests: list[urllib.request.Request] = []
    events: list[GenerationRetry] = []
    sleeps: list[float] = []

    def transport(request: urllib.request.Request) -> bytes:
        requests.append(request)
        if len(requests) < 3:
            raise http_error(504)
        return body()

    def sleep(seconds: float) -> None:
        assert events[-1].stage == "waiting"
        assert events[-1].delay_seconds >= seconds
        sleeps.append(seconds)

    answerer = replace(generator(Recorder(body())), transport=transport, sleep=sleep, stream=stream)
    with observe_generation_retries(events.append):
        assert answerer.generate("system", "user") == '{"answerable":true}'
    assert len(requests) == 3 and all(request is requests[0] for request in requests)
    assert sleeps == ([0.5] * 30 if stream else [5, 10])
    assert [(e.number, e.stage, e.delay_seconds) for e in events] == [
        (1, "waiting", 5),
        (1, "attempt", 0),
        (2, "waiting", 10),
        (2, "attempt", 0),
    ]
    assert all(
        e.max_retries == 15 and e.failure_kind == "http" and e.http_status == 504 for e in events
    )
    assert "secret" not in repr(events) and "relay.example" not in repr(events)


def test_exhaustion_never_announces_a_nonexistent_retry() -> None:
    recorder = Recorder(TimeoutError("PRIVATE_PROVIDER_ERROR"))
    events: list[GenerationRetry] = []
    with (
        observe_generation_retries(events.append),
        pytest.raises(GenerationError, match="generation_timeout"),
    ):
        generator(recorder, max_retries=2).generate("system", "user")
    assert len(recorder.requests) == 3
    assert [(e.number, e.stage) for e in events] == [
        (1, "waiting"),
        (1, "attempt"),
        (2, "waiting"),
        (2, "attempt"),
    ]
    assert all(e.failure_kind == "timeout" and e.http_status is None for e in events)
    assert "PRIVATE" not in repr(events)


@pytest.mark.parametrize("failure,retries", [(TimeoutError("private"), 0), (http_error(403), 5)])
def test_no_observation_without_another_attempt(failure: Exception, retries: int) -> None:
    recorder = Recorder(failure)
    events: list[GenerationRetry] = []
    with observe_generation_retries(events.append), pytest.raises(GenerationError):
        generator(recorder, max_retries=retries).generate("system", "user")
    assert len(recorder.requests) == 1 and not events


def test_cancelled_stream_wait_never_announces_a_started_retry() -> None:
    recorder = Recorder(TimeoutError("private"))
    events: list[GenerationRetry] = []
    cancelled = False

    def sleep(_: float) -> None:
        nonlocal cancelled
        cancelled = True

    answerer = replace(generator(recorder, max_retries=2), stream=True, sleep=sleep)
    with (
        generation_control(lambda: cancelled, lambda: 60),
        observe_generation_retries(events.append),
        pytest.raises(GenerationInterrupted, match="cancelled"),
    ):
        answerer.generate("system", "user")
    assert len(recorder.requests) == 1
    assert [(e.number, e.stage) for e in events] == [(1, "waiting")]


def test_observers_are_request_local_nested_and_cannot_break_generation() -> None:
    event = GenerationRetry(1, 5, "waiting", 5, "timeout")
    outer: list[GenerationRetry] = []
    inner: list[GenerationRetry] = []

    def broken(_: GenerationRetry) -> None:
        raise RuntimeError("display failure")

    with observe_generation_retries(outer.append):
        with observe_generation_retries(inner.append):
            emit_generation_retry(event)
        with observe_generation_retries(broken):
            recorder = Recorder(TimeoutError("private"))
            with pytest.raises(GenerationError, match="generation_timeout"):
                generator(recorder, max_retries=1).generate("system", "user")
            assert len(recorder.requests) == 2
        emit_generation_retry(event)
    emit_generation_retry(event)
    assert outer == inner == [event]

    def observe(number: int) -> list[GenerationRetry]:
        events: list[GenerationRetry] = []
        with observe_generation_retries(events.append):
            emit_generation_retry(replace(event, number=number))
        return events

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert [events[0].number for events in pool.map(observe, [1, 2])] == [1, 2]
