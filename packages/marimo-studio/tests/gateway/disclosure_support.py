"""A notebook that holds a marker in every place a reader's page must not
see, and a reader's capture of a view's streams.

`add_secrets` serves `secrets.py` with three named cells. The page shows
`shown`, whose output renders the control `shown-control`. `hidden` holds
markers in its code, output, console, the preview of the variable it binds,
and the control and widget model its output renders, and `broken` fails
with a marker in its message, its traceback, and the traceback marimo
writes to its console. A scratch run executes marked code with a marked
output, an agent posts a marked custom event, and the runtime sends a
marked widget message to each control. `capture` reads what a page's
session obtains: the catalog stream and the notebook stream fresh, the
notebook stream resumed from a cursor taken before anything ran, which
replays every live event, and the widget state when the page may read it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import msgspec

from marimo_studio._host.keys import new_shared_key
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, FrameReader

from ..upstream.support import FakeHost, message

CELLS = ("shown", "hidden", "broken")
CODE = {
    "shown": "total = 1  # SHOWN-CODE",
    "hidden": 'secret = "HIDDEN-CODE"',
    "broken": "raise ValueError  # BROKEN-CODE",
}
SHOWN = "SHOWN-OUTPUT"
"""The output of the cell the page shows, which every reader receives."""

SHOWN_CONTROL = "shown-control"
SHOWN_WIDGET = "SHOWN-WIDGET"
"""A widget message to the control of the shown cell."""
HIDDEN_CONTROL = "HIDDEN-CONTROL"
HIDDEN_MODEL = "HIDDEN-MODEL"

SOURCE = ("SHOWN-CODE", "HIDDEN-CODE", "BROKEN-CODE")
"""The markers in cell source, which only a grant with `code` receives."""

RESULTS = (
    "HIDDEN-OUTPUT",
    "HIDDEN-CONSOLE",
    "HIDDEN-VALUE",
    "HIDDEN-ERROR",
    "HIDDEN-TRACEBACK",
    "SCRATCH-CODE",
    "SCRATCH-OUTPUT",
    "AGENT-MESSAGE",
    "EDITOR-SETTING",
    HIDDEN_CONTROL,
    HIDDEN_MODEL,
    "HIDDEN-WIDGET",
)
"""The markers in results of cells the page does not show, in a variable
preview, in scratch work, in a custom event, and in an event of a kind
marimo adds, which no page receives."""

TRACEBACK = "application/vnd.marimo+traceback"
HIDDEN_EXECUTION = protocol.ExecutionId("ex-hidden")


def add_secrets(fake: FakeHost, path: str = "secrets.py") -> protocol.NotebookId:
    """Serve the marked notebook at `path` and script what each cell gives."""
    notebook = fake.add_notebook(path, CELLS, code=CODE)
    fake.script_cell(
        notebook,
        "shown",
        media=_html(
            f"{SHOWN}<marimo-ui-element object-id='{SHOWN_CONTROL}' random-id='r'>"
            "<marimo-slider></marimo-slider></marimo-ui-element>"
        ),
    )
    fake.script_cell(
        notebook,
        "hidden",
        media=_html(
            f"HIDDEN-OUTPUT<marimo-ui-element object-id='{HIDDEN_CONTROL}' "
            "random-id='h'><marimo-slider></marimo-slider></marimo-ui-element>"
            f"<marimo-anywidget data-model-id='&quot;{HIDDEN_MODEL}&quot;'>"
            "</marimo-anywidget>"
        ),
        variables=[
            protocol.Variable(
                execution_id=HIDDEN_EXECUTION,
                id=protocol.ItemId("variable-secret"),
                name="secret",
                preview="HIDDEN-VALUE",
                revision=protocol.Revision(execution_id=HIDDEN_EXECUTION, update=0),
                type="str",
            )
        ],
    )
    fake.script_cell(
        notebook,
        "broken",
        outcome=protocol.ExecutionFailedOutcome(
            error=protocol.Error(
                kind="exception",
                message="HIDDEN-ERROR",
                name="ValueError",
                range=None,
                related=(),
                severity="error",
                source="marimo",
                traceback=protocol.Media(mimetype=TRACEBACK, data="HIDDEN-TRACEBACK"),
            )
        ),
    )
    fake.script_scratch(notebook, media=_text("SCRATCH-OUTPUT"))
    return notebook


async def run_secrets(fake: FakeHost, notebook: protocol.NotebookId) -> None:
    """Run every cell and a scratch execution, then write each cell's console
    and post an agent message, as a notebook with a live runtime does."""
    await fake.start_runtime(notebook, protocol.StartRuntimeRequest(), new_shared_key())
    await fake.run(
        notebook,
        protocol.RunRequest(
            cells=tuple(
                protocol.RequestedCell(id=protocol.CellId(f"cell-{name}"))
                for name in CELLS
            )
        ),
        new_shared_key(),
    )
    await fake.execute(
        notebook,
        protocol.ExecuteRequest(code="print('SCRATCH-CODE')"),
        new_shared_key(),
    )
    executions = {
        message.execution.cell_id: message.execution.id
        for message in (await fake.notebook(notebook)).messages(
            "execution", protocol.ExecutionMessage
        )
    }
    consoles = (
        (
            executions[protocol.CellId("cell-shown")],
            protocol.ConsoleText(stream="stdout", text="SHOWN-CONSOLE"),
        ),
        (
            HIDDEN_EXECUTION,
            protocol.ConsoleText(stream="stdout", text="HIDDEN-CONSOLE"),
        ),
        (
            executions[protocol.CellId("cell-broken")],
            protocol.ConsoleMedia(
                media=protocol.Media(mimetype=TRACEBACK, data="HIDDEN-TRACEBACK")
            ),
        ),
    )
    for index, (execution, content) in enumerate(consoles):
        console = protocol.Console(
            content=content,
            execution_id=execution,
            id=protocol.ItemId(f"console-{index}"),
            seq=0,
        )
        fake.publish(notebook, "console", message(console))
    fake.publish(
        notebook,
        "custom",
        msgspec.json.encode(
            {
                "custom": {
                    "type": "marimo.pair.agent-message",
                    "data": "AGENT-MESSAGE",
                },
                "time": "2026-12-18T12:00:00Z",
            }
        ),
    )
    fake.publish(
        notebook,
        "marimo.configuration",
        msgspec.json.encode({"marimo.configuration": {"theme": "EDITOR-SETTING"}}),
    )
    for notification in (
        {
            "op": "send-ui-element-message",
            "ui_element": SHOWN_CONTROL,
            "message": {"note": SHOWN_WIDGET},
        },
        {
            "op": "send-ui-element-message",
            "ui_element": HIDDEN_CONTROL,
            "message": {"note": "HIDDEN-WIDGET"},
        },
        {
            "op": "model-lifecycle",
            "model_id": HIDDEN_MODEL,
            "message": {"method": "update", "state": {"note": "HIDDEN-WIDGET"}},
        },
    ):
        fake.publish(notebook, "marimo", msgspec.json.encode({"marimo": notification}))


def widget_state(runtime: protocol.Runtime) -> tuple[protocol.Runtime, dict[str, Any]]:
    """The runtime and widget models to serve beside the marked notebook."""
    return runtime, {
        HIDDEN_MODEL: {
            "op": "model-lifecycle",
            "model_id": HIDDEN_MODEL,
            "message": {
                "method": "open",
                "state": {"note": "HIDDEN-WIDGET"},
                "buffer_paths": [],
                "buffers": [],
            },
        }
    }


@dataclass(frozen=True)
class Capture:
    """What a page's session read from a view's streams."""

    catalog: tuple[Frame, ...]
    snapshot: tuple[Frame, ...]
    replay: tuple[Frame, ...]
    widgets: bytes = b""

    @property
    def text(self) -> str:
        return (
            b"".join(
                frame.raw for frame in (*self.catalog, *self.snapshot, *self.replay)
            )
            + self.widgets
        ).decode()

    def records(self, kind: str) -> list[dict[str, object]]:
        return [
            msgspec.json.decode(frame.data)[kind]
            for frame in (*self.catalog, *self.snapshot, *self.replay)
            if frame.event == kind
        ]


async def capture(
    http: httpx.AsyncClient,
    api: str,
    notebook: str,
    cursor: str,
    headers: dict[str, str],
) -> Capture:
    """Read the catalog and notebook streams below `api` to `ready`, the
    notebook stream resumed from `cursor` through every event after it, and
    the widget state when the page may read it."""
    events = f"{api}/notebooks/{notebook}/events"
    widgets = await http.get(
        f"{api}/notebooks/{notebook}/runtime/studio/widgets", headers=headers
    )
    return Capture(
        await _read(http, f"{api}/events", headers),
        await _read(http, events, headers),
        await _read(http, events, {**headers, "Last-Event-ID": cursor}),
        widgets.content if widgets.status_code == 200 else b"",
    )


async def _read(
    http: httpx.AsyncClient, path: str, headers: dict[str, str]
) -> tuple[Frame, ...]:
    seen: list[Frame] = []
    async with http.stream("GET", path, headers=headers) as response:
        assert response.status_code == 200, await response.aread()
        reader = FrameReader()
        async for chunk in response.aiter_raw():
            for frame in reader.feed(chunk):
                seen.append(frame)
                if frame.event == "ready":
                    return tuple(seen)
    raise AssertionError(f"{path} ended before ready")


def _text(data: str) -> protocol.Media:
    return protocol.Media(mimetype="text/plain", data=data)


def _html(data: str) -> protocol.Media:
    return protocol.Media(mimetype="text/html", data=data)
