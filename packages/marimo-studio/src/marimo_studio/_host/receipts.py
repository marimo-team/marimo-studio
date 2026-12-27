"""Receipts for mutations Studio performs itself, kept for the retry window.

A client that loses a response retries with the same `Idempotency-Key`.
`Receipts.once` performs the request the first time and answers each retry
with the first answer, so the work happens once. It follows the reference
host's rules: a key's receipt names a fingerprint of the operation, the
notebook, and the request, the same key with another request is a
`Conflict`, a failed call reserves nothing, and the receipt lives for
`WINDOW` seconds after the call settles.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Generic, TypeVar, cast

import anyio
import msgspec

from marimo_studio._host.errors import Conflict

T = TypeVar("T")

WINDOW = 300.0
"""Seconds a receipt outlives its call: long enough for a client's retry
backoff after a lost response."""


def fingerprint(operation: str, notebook_id: str, request: object) -> str:
    """The identity of one request, for comparing a retry with the original."""
    return hashlib.sha256(
        msgspec.json.encode((operation, notebook_id, request))
    ).hexdigest()


@dataclass
class _Receipt(Generic[T]):
    fingerprint: str
    settled: anyio.Event = field(default_factory=anyio.Event)
    answer: T | None = None
    error: BaseException | None = None
    expires_at: float | None = None


class Receipts(Generic[T]):
    """The answers of one kind of mutation, by request key.

    Owner: the adapter that performs the mutations. Calls run on the event
    loop and are safe to make concurrently. `clock` returns monotonic seconds.
    """

    def __init__(
        self, *, window: float = WINDOW, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._window = window
        self._clock = clock
        self._receipts: dict[str, _Receipt[T]] = {}

    async def once(
        self, key: str, fingerprint: str, call: Callable[[], Awaitable[T]]
    ) -> T:
        """`call`'s answer, performing it only for the first request with `key`.

        A retry with the same fingerprint waits for the first call and returns
        its answer, or raises its error. Another fingerprint raises
        `Conflict`. A call that raises drops the receipt, so the key is free
        again. Cancelling the first caller does not cancel its call, which
        settles for the retries that wait on it, so `call` must end within
        its own deadline.
        """
        self._sweep()
        receipt = self._receipts.get(key)
        if receipt is not None:
            if receipt.fingerprint != fingerprint:
                raise Conflict(f"Idempotency-Key {key} was used for another request")
            await receipt.settled.wait()
            if receipt.error is not None:
                raise receipt.error
            return cast(T, receipt.answer)
        receipt = _Receipt[T](fingerprint)
        self._receipts[key] = receipt
        try:
            # A waiter's disconnect must not abandon work another retry of
            # the same key is waiting on.
            answer = await _shielded(call)
        except BaseException as error:
            receipt.error = error
            self._receipts.pop(key, None)
            raise
        else:
            receipt.answer = answer
            receipt.expires_at = self._clock() + self._window
            return answer
        finally:
            receipt.settled.set()

    def _sweep(self) -> None:
        now = self._clock()
        for key, receipt in tuple(self._receipts.items()):
            if receipt.expires_at is not None and now >= receipt.expires_at:
                del self._receipts[key]


async def _shielded(call: Callable[[], Awaitable[T]]) -> T:
    with anyio.CancelScope(shield=True):
        return await call()
    # A shielded scope that is never cancelled swallows nothing.
    raise AssertionError("unreachable")
