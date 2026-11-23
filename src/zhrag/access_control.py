"""Authorization checks shared by API, retrieval stages and background workers."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_CHECK: ContextVar[Callable[[], None] | None] = ContextVar("access_check", default=None)


@contextmanager
def access_control(check: Callable[[], None] | None) -> Iterator[None]:
    token = _CHECK.set(check)
    try:
        yield
    finally:
        _CHECK.reset(token)


def check_access() -> None:
    check = _CHECK.get()
    if check is not None:
        check()
