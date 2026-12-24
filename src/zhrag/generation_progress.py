"""Request-local observations of internal retries, independent of model input."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class GenerationRetry:
    number: int
    max_retries: int
    stage: Literal["waiting", "attempt"]
    delay_seconds: float
    failure_kind: str
    http_status: int | None = None


_OBSERVER: ContextVar[Callable[[GenerationRetry], None] | None] = ContextVar(
    "generation_retry_observer", default=None
)


def emit_generation_retry(retry: GenerationRetry) -> None:
    observer = _OBSERVER.get()
    if observer is not None:
        with suppress(Exception):
            observer(retry)


@contextmanager
def observe_generation_retries(
    observer: Callable[[GenerationRetry], None] | None,
) -> Iterator[None]:
    token = _OBSERVER.set(observer)
    try:
        yield
    finally:
        _OBSERVER.reset(token)
