"""The frames of a rerun, as each marimo release sends them.

Cell `c` displays `42` from `e1`. Its source changes while `e2` waits, so the
host skips `e2` as superseded, and `e3` runs, clears its output, and displays
`43`. `RERUN` is the host protocol's own example of a host that keeps `e1`
until `e3` completes. marimo 0.26.0 removes `e1`, its output first, before
it queues the next execution.
"""

from __future__ import annotations

import msgspec

from marimo_studio._upstream.port import Frame

SUPERSEDED = {
    "kind": "skipped",
    "reason": "superseded",
    "message": "A newer run replaced this one.",
    "related": [],
}


def record(kind: str, **fields: object) -> Frame:
    return Frame.of(kind, msgspec.json.encode({kind: fields}))


def removed(kind: str, name: str) -> Frame:
    return Frame.of(f"{kind}.removed", msgspec.json.encode({"id": name}))


def execution(
    name: str,
    second: int | None,
    status: str = "completed",
    outcome: object = None,
    cell: str | None = "c",
) -> Frame:
    state: dict[str, object] = {"status": status}
    if status != "queued":
        state["started_at"] = "2026-12-26T12:00:00Z"
    if status == "completed":
        state |= {
            "completed_at": "2026-12-26T12:00:59Z",
            "outcome": outcome or {"kind": "succeeded"},
            "depends_on": {},
        }
    created = None if second is None else f"2026-12-26T12:00:{second:02}Z"
    return record(
        "execution",
        id=name,
        cell_id=cell,
        caused_by_id=None,
        code_fingerprint="fp",
        created_at=created,
        run_id=f"run-{name}",
        runtime_id="rt",
        state=state,
    )


def output(owner: str, data: str | None) -> Frame:
    media = None if data is None else {"mimetype": "text/html", "data": data}
    return record("output", id=f"{owner}:output", execution_id=owner, media=media)


FIRST = (execution("e1", 1), output("e1", "42"))

RERUN = (
    execution("e2", 2, "queued"),
    execution("e2", 2, outcome=SUPERSEDED),
    removed("execution", "e2"),
    execution("e3", 3, "queued"),
    execution("e3", 3, "running"),
    output("e3", None),
    output("e3", "43"),
    execution("e3", 3),
    removed("execution", "e1"),
)

RERUN_0_26_0 = (
    removed("output", "e1:output"),
    removed("execution", "e1"),
    execution("e2", 2, "queued"),
    execution("e2", 2, outcome=SUPERSEDED),
    removed("output", "e2:output"),
    removed("execution", "e2"),
    *RERUN[3:-1],
)
