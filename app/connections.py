"""How many connections are open to each source, shared by everything that streams through
this server for someone watching (a "viewer", such as the web player) and the stream tests.

Providers cap connections per account (sources.max_connections). Someone watching matters more than
a test: a viewer waits only for tests that are already running, new tests let a waiting viewer go
first, and a test skips its stream when viewers hold every connection, because a waiting test
would block the job queue for as long as someone watches.
"""
import threading
from collections import Counter
from contextlib import contextmanager

_cond = threading.Condition()
_viewers: Counter = Counter()
_tests: Counter = Counter()
_waiting: Counter = Counter()


@contextmanager
def for_test(source_id: int, limit: int | None):
    """Yields True with a connection reserved, or False when viewers hold them all."""
    limit = max(1, limit or 1)
    with _cond:
        while (got := _viewers[source_id] < limit) and (
                _waiting[source_id] or _viewers[source_id] + _tests[source_id] >= limit):
            _cond.wait(1)
        if got:
            _tests[source_id] += 1
    try:
        yield got
    finally:
        if got:
            with _cond:
                _tests[source_id] -= 1
                _cond.notify_all()


def take_for_viewer(source_id: int, limit: int | None, cancelled: threading.Event) -> bool:
    """Reserve a connection until `release_viewer`. False when other viewers hold them all, or on `cancelled`.
    Can wait for a running test, so call it from a thread."""
    limit = max(1, limit or 1)
    with _cond:
        _waiting[source_id] += 1
        try:
            while not cancelled.is_set():
                if _viewers[source_id] >= limit:
                    return False
                if _viewers[source_id] + _tests[source_id] < limit:
                    _viewers[source_id] += 1
                    return True
                _cond.wait(0.5)
            return False
        finally:
            _waiting[source_id] -= 1
            _cond.notify_all()


def release_viewer(source_id: int) -> None:
    with _cond:
        _viewers[source_id] -= 1
        _cond.notify_all()


def viewers(source_id: int) -> int:
    with _cond:
        return _viewers[source_id]
