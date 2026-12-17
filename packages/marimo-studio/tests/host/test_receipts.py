"""Receipts answer retries of Studio's own mutations within the window."""

from __future__ import annotations

import anyio
import pytest

from marimo_studio._host.errors import Conflict, NoRuntime
from marimo_studio._host.receipts import WINDOW, Receipts, fingerprint

pytestmark = pytest.mark.anyio


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Calls:
    def __init__(self) -> None:
        self.count = 0

    async def answer(self) -> str:
        self.count += 1
        return f"answer-{self.count}"


ONE = fingerprint("studio.widget.send", "nb-1", {"kind": "set_values"})
OTHER = fingerprint("studio.widget.send", "nb-1", {"kind": "invoke"})


async def test_a_retry_returns_the_first_answer_without_calling_again() -> None:
    receipts: Receipts[str] = Receipts()
    calls = Calls()

    first = await receipts.once("k", ONE, calls.answer)
    again = await receipts.once("k", ONE, calls.answer)

    assert (first, again, calls.count) == ("answer-1", "answer-1", 1)


async def test_the_same_key_for_another_request_conflicts() -> None:
    receipts: Receipts[str] = Receipts()
    calls = Calls()
    await receipts.once("k", ONE, calls.answer)

    with pytest.raises(Conflict):
        await receipts.once("k", OTHER, calls.answer)
    assert calls.count == 1


def test_a_fingerprint_names_the_operation_notebook_and_request() -> None:
    assert (
        len(
            {
                fingerprint("studio.widget.send", "nb-1", {"kind": "set_values"}),
                fingerprint("studio.widget.read", "nb-1", {"kind": "set_values"}),
                fingerprint("studio.widget.send", "nb-2", {"kind": "set_values"}),
                fingerprint("studio.widget.send", "nb-1", {"kind": "invoke"}),
            }
        )
        == 4
    )


async def test_a_failed_call_reserves_no_key() -> None:
    receipts: Receipts[str] = Receipts()
    calls = Calls()

    async def refused() -> str:
        raise NoRuntime("no runtime")

    with pytest.raises(NoRuntime):
        await receipts.once("k", ONE, refused)

    assert await receipts.once("k", OTHER, calls.answer) == "answer-1"


async def test_a_receipt_expires_once_the_window_passes_after_settling() -> None:
    clock = Clock()
    receipts: Receipts[str] = Receipts(clock=clock)
    calls = Calls()
    await receipts.once("k", ONE, calls.answer)

    clock.now += WINDOW - 1
    assert await receipts.once("k", ONE, calls.answer) == "answer-1"
    clock.now += 1
    assert await receipts.once("k", OTHER, calls.answer) == "answer-2"


async def test_a_retry_during_the_call_waits_for_its_answer() -> None:
    receipts: Receipts[str] = Receipts()
    release = anyio.Event()
    calls = Calls()
    answers: list[str] = []

    async def slow() -> str:
        await release.wait()
        return await calls.answer()

    async def first() -> None:
        answers.append(await receipts.once("k", ONE, slow))

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(first)
        await anyio.wait_all_tasks_blocked()
        tasks.start_soon(first)
        await anyio.wait_all_tasks_blocked()
        release.set()

    assert (answers, calls.count) == (["answer-1", "answer-1"], 1)


async def test_cancelling_the_first_caller_leaves_its_call_to_settle() -> None:
    receipts: Receipts[str] = Receipts()
    release = anyio.Event()
    calls = Calls()
    scopes: list[anyio.CancelScope] = []

    async def slow() -> str:
        await release.wait()
        return await calls.answer()

    async def first() -> None:
        with anyio.CancelScope() as scope:
            scopes.append(scope)
            await receipts.once("k", ONE, slow)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(first)
        await anyio.wait_all_tasks_blocked()
        scopes[0].cancel()
        release.set()

    assert await receipts.once("k", ONE, calls.answer) == "answer-1"
    assert calls.count == 1
