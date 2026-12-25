"""`marimo-studio view export` records a view from a marimo host it starts."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sysconfig
import typing
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import anyio
import httpx
import msgspec
import pytest
from marimo_export import Rules, Transform, open_recording
from marimo_export.recording import (
    Event,
    MediaValue,
    ReadInfo,
    Recording,
    RecordingError,
    SourceInfo,
    State,
)
from marimo_export.wire import canonical_json_bytes

from marimo_studio._composition import compose_host
from marimo_studio._protocol import protocol
from marimo_studio._providers.builtin.typst import provider as typst
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._workspace.project_manifest import encode_view_manifest

from ..gateway.asgi_support import redeem
from ..live_support import KERNEL_MARIMO, WIDGET_MARIMO, environment, processes_of

posix = pytest.mark.skipif(os.name != "posix", reason="hosts are verified on POSIX")
STUDIO = str(Path(sysconfig.get_path("scripts")) / "marimo-studio")
NOTEBOOK = """# /// script
# [tool.marimo-studio]
# default = "report"
# ///

import marimo

app = marimo.App()


@app.cell
def setup():
    import marimo as mo
    import pandas as pd

    return mo, pd


@app.cell
def numbers(pd):
    frame = pd.DataFrame({"x": [1, 2, 3], "y": ["a", "b", "c"]})
    total = 40 + 2
    return frame, total


@app.cell
def level(mo):
    slider = mo.ui.slider(1, 10, value=3, label="Level")
    slider
    return (slider,)


if __name__ == "__main__":
    app.run()
"""
DOCUMENT = """<!doctype html>
<html lang="en">
  <head><meta charset="utf-8" /><title>Report</title></head>
  <body>
    <main id="app-shell">
      <strong id="total" mo-value="total"></strong>
      <span id="frame" mo-value="frame"></span>
      <marimo-output value="frame"></marimo-output>
      <span mo-value="unbound"></span>
      <span mo-value="total.missing"></span>
      <marimo-output value="total" accept="image/png"></marimo-output>
      <marimo-cell name="level"></marimo-cell>
    </main>
  </body>
</html>
"""


# A client ignores events whose names the contract does not define, such as
# the pinned host's `analysis`, so the recording keeps them as the gateway
# relayed them.
KNOWN = {
    member.__struct_config__.tag
    for member in typing.get_args(typing.get_args(protocol.Event)[0])
}


def notebook_in(root: Path) -> Path:
    notebook = root / "report.py"
    notebook.write_text(NOTEBOOK, encoding="utf-8")
    view = root / "studio" / "report" / "report"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values", "controls", "run")),
        encoding="utf-8",
    )
    (view / "index.html").write_text(DOCUMENT, encoding="utf-8")
    return notebook


def data_of(event: Event) -> dict[str, typing.Any]:
    """The event's data as `json` reads it."""
    return json.loads(canonical_json_bytes(event.data))


def cell_ids(recording: Recording, *names: str) -> list[str]:
    cells = [
        data_of(event)["cell"]
        for event in recording.state().snapshot().events
        if event.kind == "cell"
    ]
    return [cell["id"] for cell in cells if cell["name"] in names]


def reads_in(state: State) -> dict[str, tuple[ReadInfo, MediaValue]]:
    """Each value `state` recorded as data, by its variable, with its bytes."""
    reads: dict[str, tuple[ReadInfo, MediaValue]] = {}
    for name in state.read_names:
        info = state.read_meta(name)
        assert info is not None
        if info.accepted != "*/*":
            reads[info.variable] = (info, state.read(name))
    return reads


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_an_export_records_the_view_from_a_host_it_starts(tmp_path: Path) -> None:
    notebook = notebook_in(tmp_path)
    output = tmp_path / "site"
    state = tmp_path / "state"

    completed = subprocess.run(
        [
            STUDIO,
            "view",
            "export",
            "report",
            "--target",
            str(notebook),
            "--output",
            str(output),
            "--marimo",
            shlex.join(KERNEL_MARIMO),
            "--json",
        ],
        env=environment(state),
        capture_output=True,
        check=False,
        timeout=240,
    )

    assert completed.returncode == 0, completed.stderr.decode()
    result = json.loads(completed.stdout)
    assert result["output"] == str(output.resolve())
    assert {warning["code"] for warning in result["warnings"]} == {
        "value-missing",
        "value-unavailable",
    }
    assert len(result["warnings"]) == 3
    assert processes_of(state) == []
    assert (output / "index.html").is_file()
    assert (output / "_marimo-studio" / "assets" / "runtime.js").is_file()
    assert (output / "_marimo-studio" / "assets" / "renderer" / "renderer.js").is_file()
    assert not (output / "_marimo-studio" / "assets" / "studio.js").exists()
    assert sum(1 for path in output.rglob("*") if path.is_file()) == result["files"]

    recording = open_recording(output)
    recording.verify()
    assert recording.inputs == {}
    assert [entry.names for entry in recording.states] == [("default",)]
    assert recording.outputs == tuple(cell_ids(recording, "level"))
    state = recording.state()
    snapshot = state.snapshot()
    for stream in (recording.catalog, snapshot.events):
        assert stream[-1].kind == "ready"
        for event in (event for event in stream if event.kind in KNOWN):
            frame = {"event": event.kind, "data": event.data}
            if event.id is not None:
                frame["id"] = event.id
            msgspec.json.decode(canonical_json_bytes(frame), type=protocol.Event)
    reads = reads_in(state)
    assert set(reads) == {"total", "frame"}
    assert set(state.read_names) == {"total", "frame", "frame@display"}
    pointer = state.read_problem("total.missing")
    assert pointer is not None
    assert pointer.problem.status == 404
    assert pointer.problem.type == "urn:marimo:problem:not-found"
    rejected = state.read_problem("total@image/png")
    assert rejected is not None
    assert rejected.problem.status == 406
    assert rejected.problem.type == "urn:marimo-studio:problem:not-acceptable"
    assert rejected.problem.detail is not None
    assert "Fix: " in rejected.problem.detail
    total = state.read_meta("total")
    frame_info = state.read_meta("frame")
    assert total is not None and frame_info is not None
    total_value = state.read("total")
    frame_value = state.read("frame")
    assert pointer.revision == rejected.revision == total.revision
    assert total.accepted == "application/json"
    assert total.media.mimetype == "application/json"
    assert total_value.bytes == b"42"
    assert frame_info.media.mimetype == "application/vnd.apache.arrow.stream"
    assert len(frame_value.bytes) == frame_info.media.size
    # The page's value host and output host of `frame` each replay their read.
    data = state.read(
        "frame", accept=("application/vnd.apache.arrow.stream", "application/json")
    )
    shown = state.read("frame@display", accept=("*/*",))
    shown_info = state.read_meta("frame@display")
    assert data.mimetype == "application/vnd.apache.arrow.stream"
    assert shown_info is not None and shown_info.accepted == "*/*"
    assert shown.mimetype != "application/vnd.apache.arrow.stream"
    (runtime,) = (
        data_of(event)["runtime"]
        for event in snapshot.events
        if event.kind == "runtime"
    )
    assert snapshot.widgets is not None
    assert snapshot.widgets.runtime_id == runtime["id"]


ORDERS = """
@app.cell
def sales():
    from fractions import Fraction

    orders = [
        {"region": "north", "total": Fraction(1, 2)},
        {"region": "south", "total": Fraction(2, 1)},
        {"region": "north", "total": Fraction(3, 2)},
    ]
    return Fraction, orders


"""
VALUES = """
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
transform = "transforms.py:count_by_region"
accept = ["application/json"]

[values.orders-rows]
variable = "orders"
accept = ["application/json"]
"""
TRANSFORMS = """def count_by_region(orders):
    counts = {}
    for order in orders:
        counts[order["region"]] = counts.get(order["region"], 0) + 1
    return counts
"""
RULES = 'def register(rules):\n    rules.data("fractions:Fraction", float)\n'


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_an_export_records_each_declared_value_under_its_name(tmp_path: Path) -> None:
    notebook = notebook_in(tmp_path)
    notebook.write_text(
        NOTEBOOK.replace(
            'if __name__ == "__main__":', ORDERS + 'if __name__ == "__main__":'
        ),
        encoding="utf-8",
    )
    view = tmp_path / "studio" / "report" / "report"
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values",)) + VALUES,
        encoding="utf-8",
    )
    (view / "transforms.py").write_text(TRANSFORMS, encoding="utf-8")
    (view / "rules.py").write_text(RULES, encoding="utf-8")
    (view / "index.html").write_text(
        DOCUMENT.replace("</main>", '<span mo-value="order-counts"></span></main>'),
        encoding="utf-8",
    )
    output = tmp_path / "site"

    completed = subprocess.run(
        [
            STUDIO,
            "view",
            "export",
            "report",
            "--target",
            str(notebook),
            "--output",
            str(output),
            "--marimo",
            shlex.join(KERNEL_MARIMO),
            "--json",
        ],
        env=environment(tmp_path / "state"),
        capture_output=True,
        check=False,
        timeout=240,
    )

    assert completed.returncode == 0, completed.stderr.decode()
    recording = open_recording(output)
    recording.verify()
    state = recording.state()
    counts = state.read_meta("order-counts")
    assert counts is not None
    assert (counts.variable, counts.accept, counts.accepted) == (
        "orders",
        ("application/json",),
        "application/json",
    )
    transform = Transform.from_file(view / "transforms.py", "count_by_region")
    assert counts.transform == SourceInfo("python", transform.sha256)
    assert state.read("order-counts").json() == {"north": 2, "south": 1}
    assert state.read("orders-rows", accept=("application/json",)).json() == [
        {"region": "north", "total": 0.5},
        {"region": "south", "total": 2.0},
        {"region": "north", "total": 1.5},
    ]
    assert recording.provenance.rules == (
        SourceInfo("python", Rules.from_file(view / "rules.py").sha256),
    )
    with pytest.raises(RecordingError) as refused:
        state.read("order-counts", accept=("image/png",))
    assert refused.value.available == ("application/json",)


JITTER = "import random\n\n\ndef jitter(value):\n    return random.random()\n"
BROKEN_RULES = "import not_installed_pkg\n\n\ndef register(rules):\n    pass\n"


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
@pytest.mark.parametrize(
    ("values", "files", "code", "detail"),
    [
        (
            '\n[values.jitter]\nvariable = "total"\n'
            'transform = "transforms.py:jitter"\n',
            {"transforms.py": JITTER},
            "nondeterministic",
            "The transform in transforms.py gave different application/json bytes",
        ),
        (
            '\nrules = ["rules.py"]\n',
            {"rules.py": BROKEN_RULES},
            "invalid-request",
            "No module named 'not_installed_pkg' (rules.py, line 1)",
        ),
    ],
    ids=["nondeterministic transform", "rules that do not load"],
)
def test_an_export_fails_when_the_view_s_reads_cannot_run(
    tmp_path: Path,
    values: str,
    files: dict[str, str],
    code: str,
    detail: str,
) -> None:
    notebook = notebook_in(tmp_path)
    view = tmp_path / "studio" / "report" / "report"
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values",)) + values,
        encoding="utf-8",
    )
    for name, text in files.items():
        (view / name).write_text(text, encoding="utf-8")
    page = '<span mo-value="jitter"></span>' if "jitter" in values else ""
    (view / "index.html").write_text(
        DOCUMENT.replace("</main>", f"{page}</main>"), encoding="utf-8"
    )
    output = tmp_path / "site"

    completed = subprocess.run(
        [
            STUDIO,
            "view",
            "export",
            "report",
            "--target",
            str(notebook),
            "--output",
            str(output),
            "--marimo",
            shlex.join(KERNEL_MARIMO),
            "--json",
        ],
        env=environment(tmp_path / "state"),
        capture_output=True,
        check=False,
        timeout=240,
    )

    assert completed.returncode == 3, completed.stderr.decode()
    (diagnostic,) = [
        event
        for line in completed.stderr.splitlines()
        if (event := json.loads(line)).get("severity") == "error"
    ]
    assert diagnostic["details"]["code"] == code
    assert detail in diagnostic["message"]
    assert not output.exists()


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_an_export_records_a_value_past_the_plan_value_budget_as_too_large(
    tmp_path: Path,
) -> None:
    notebook = notebook_in(tmp_path)
    notebook.write_text(
        NOTEBOOK.replace(
            'if __name__ == "__main__":',
            '@app.cell\ndef payload():\n    big = "x" * 32768\n    return (big,)\n\n\n'
            'if __name__ == "__main__":',
        ),
        encoding="utf-8",
    )
    view = tmp_path / "studio" / "report" / "report"
    (view / "index.html").write_text(
        DOCUMENT.replace("</main>", '<span mo-value="big"></span></main>'),
        encoding="utf-8",
    )
    output = tmp_path / "site"
    state = tmp_path / "state"
    command = [
        STUDIO,
        "view",
        "export",
        "report",
        "--target",
        str(notebook),
        "--output",
        str(output),
        "--marimo",
        shlex.join(KERNEL_MARIMO),
        "--json",
        "--force",
    ]

    def export(member_bytes: int) -> subprocess.CompletedProcess[bytes]:
        (view / "states.yaml").write_text(
            f"limits:\n  member_bytes: {member_bytes}\n", encoding="utf-8"
        )
        return subprocess.run(
            command,
            env=environment(state),
            capture_output=True,
            check=False,
            timeout=240,
        )

    too_small = export(16384)
    assert too_small.returncode == 0, too_small.stderr.decode()
    recording = open_recording(output)
    recording.verify()
    recorded = recording.state().read_problem("big")
    assert recorded is not None
    assert (recorded.problem.type, recorded.problem.status) == (
        "urn:marimo-studio:problem:too-large",
        413,
    )
    warned = [
        event
        for line in too_small.stderr.splitlines()
        if (event := json.loads(line)).get("code") == "value-unavailable"
        and event["message"].startswith("big ")
    ]
    assert len(warned) == 1 and "answered 413" in warned[0]["message"]

    raised = export(65536)
    assert raised.returncode == 0, raised.stderr.decode()
    recording = open_recording(output)
    recording.verify()
    _, big = reads_in(recording.state())["big"]
    assert big.json() == "x" * 32768


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
@pytest.mark.skipif(
    not typst.availability().available, reason="marimo-studio[typst] is unavailable"
)
def test_a_render_failure_preserves_the_export_destination(tmp_path: Path) -> None:
    notebook = notebook_in(tmp_path)
    view = tmp_path / "studio" / "report" / "report"
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/typst", ("values",)), encoding="utf-8"
    )
    (view / "main.typ").write_text(
        '#if "marimo-values" in sys.inputs {\n'
        '  assert(false, message: "render failed")\n'
        "}\n"
        "Report\n",
        encoding="utf-8",
    )
    export_root = tmp_path / "exports"
    export_root.mkdir()
    output = export_root / "site"
    output.mkdir()
    previous = output / "index.html"
    previous.write_bytes(b"Previous export")
    state = tmp_path / "state"

    completed = subprocess.run(
        [
            STUDIO,
            "view",
            "export",
            "report",
            "--target",
            str(notebook),
            "--output",
            str(output),
            "--marimo",
            shlex.join(KERNEL_MARIMO),
            "--force",
            "--json",
        ],
        env=environment(state),
        capture_output=True,
        check=False,
        timeout=240,
    )

    assert completed.returncode == 3, completed.stderr.decode()
    assert completed.stdout == b""
    (diagnostic,) = [
        event
        for line in completed.stderr.splitlines()
        if (event := json.loads(line)).get("severity") == "error"
    ]
    assert diagnostic["code"] == "export-error"
    assert diagnostic["details"]["code"] == "typst-compile-error"
    assert "main.typ could not render for the export" in diagnostic["message"]
    assert previous.read_bytes() == b"Previous export"
    assert sorted(output.iterdir()) == [previous]
    assert sorted(export_root.iterdir()) == [output]
    assert processes_of(state) == []


LEVEL_CSS = b"#total { font-weight: bold; }\n"


def notebook_with_public_file(root: Path) -> Path:
    notebook = notebook_in(root)
    notebook.write_text(
        NOTEBOOK.replace(
            "    slider\n",
            '    mo.vstack([mo.Html(\'<link rel="stylesheet" '
            'href="./public/styles/level.css">\'), slider])\n',
        ),
        encoding="utf-8",
    )
    styles = root / "public" / "styles"
    styles.mkdir(parents=True)
    (styles / "level.css").write_bytes(LEVEL_CSS)
    return notebook


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_a_live_view_serves_its_notebooks_public_file(tmp_path: Path) -> None:
    notebook = notebook_with_public_file(tmp_path)
    async with compose_host(
        notebook,
        command=KERNEL_MARIMO,
        environment=environment(tmp_path / "state"),
        serve=serving,
    ) as assembly:
        (link,) = assembly.views
        async with httpx.AsyncClient(base_url=link.origin, trust_env=False) as http:
            assert (await redeem(http, link.url)).status_code == 204

            response = await http.get("/report/public/styles/level.css")
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/css")
            assert response.content == LEVEL_CSS


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_an_export_copies_a_notebook_outputs_public_file(tmp_path: Path) -> None:
    notebook = notebook_with_public_file(tmp_path)
    output = tmp_path / "site"
    completed = subprocess.run(
        [
            STUDIO,
            "view",
            "export",
            "report",
            "--target",
            str(notebook),
            "--output",
            str(output),
            "--marimo",
            shlex.join(KERNEL_MARIMO),
            "--json",
        ],
        env=environment(tmp_path / "state"),
        capture_output=True,
        check=False,
        timeout=240,
    )

    assert completed.returncode == 0, completed.stderr.decode()
    recording = open_recording(output)
    asset = "public/styles/level.css"
    assert recording.state().file(asset).bytes == LEVEL_CSS
    assert (output / asset).read_bytes() == LEVEL_CSS


STATES_NOTEBOOK = """# /// script
# [tool.marimo-studio]
# default = "states"
# ///

import marimo

app = marimo.App()


@app.cell
def setup():
    import marimo as mo
    import pandas as pd

    return mo, pd


@app.cell
def shared(pd):
    table = pd.DataFrame({"x": list(range(1000))})
    return (table,)


@app.cell
def choices(mo):
    size = mo.ui.slider(1, 3, value=1, label="Size")
    color = mo.ui.dropdown(["red", "blue"], value="red", label="Color")
    mo.hstack([size, color])
    return color, size


@app.cell
def picked_out(color, size):
    picked = f"{color.value} {size.value}"
    return (picked,)


if __name__ == "__main__":
    app.run()
"""
STATES_DOCUMENT = """<!doctype html>
<html lang="en">
  <head><meta charset="utf-8" /><title>States</title></head>
  <body>
    <main id="app-shell">
      <marimo-cell name="choices"></marimo-cell>
      <span id="picked" mo-value="picked"></span>
      <span id="table" mo-value="table"></span>
    </main>
  </body>
</html>
"""
STATES = """default_state: default
states:
  default: {}
matrix:
  size: [1, 2, 3]
  color:
    - [red]
    - [blue]
"""


def states_notebook_in(root: Path) -> Path:
    notebook = root / "choices.py"
    notebook.write_text(STATES_NOTEBOOK, encoding="utf-8")
    view = root / "studio" / "choices" / "states"
    view.mkdir(parents=True)
    (view / "view.toml").write_text(
        encode_view_manifest("marimo-studio/vanilla", ("values", "controls")),
        encoding="utf-8",
    )
    (view / "index.html").write_text(STATES_DOCUMENT, encoding="utf-8")
    (view / "states.yaml").write_text(STATES, encoding="utf-8")
    return notebook


def export_states(
    notebook: Path,
    output: Path,
    state_directory: Path,
    command: tuple[str, ...] = KERNEL_MARIMO,
) -> list[str]:
    return [
        STUDIO,
        "view",
        "export",
        "states",
        "--target",
        str(notebook),
        "--output",
        str(output),
        "--marimo",
        shlex.join(command),
        "--record-timeout",
        "120",
        "--json",
    ]


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_an_export_records_each_state_its_plan_declares(tmp_path: Path) -> None:
    notebook = states_notebook_in(tmp_path)
    output = tmp_path / "site"
    state_directory = tmp_path / "state"

    completed = subprocess.run(
        export_states(notebook, output, state_directory),
        env=environment(state_directory),
        capture_output=True,
        check=False,
        timeout=240,
    )

    assert completed.returncode == 0, completed.stderr.decode()
    assert json.loads(completed.stdout)["warnings"] == []
    recording = open_recording(output)
    recording.verify()
    assert recording.inputs == {"color": "control", "size": "control"}
    assert len(recording.states) == 6
    assert recording.state({"size": 1, "color": ["red"]}).names == (
        recording.state().names
    )
    picked: set[bytes] = set()
    tables: set[bytes] = set()
    for entry in recording.states:
        state = recording.state(entry.inputs)
        reads = reads_in(state)
        info, value = reads["picked"]
        assert info.media.mimetype == "application/json"
        picked.add(value.bytes)
        tables.add(reads["table"][1].bytes)
        snapshot = state.snapshot()
        assert snapshot.widgets is not None
        size = snapshot.controls["size"].object_id
        assert snapshot.widgets.values.get(size, 1) == entry.inputs["size"]
    assert picked == {
        f'"{color} {size}"'.encode() for color in ("red", "blue") for size in (1, 2, 3)
    }
    assert len(tables) == 1
    assert processes_of(state_directory) == []


BIG_CELL = """

@app.cell
def big_out(mo, size):
    mo.stop(size.value < 3)
    big = size.value * 10
    return (big,)
"""
DECLARED_VALUES = """
[values.size]
variable = "picked"

[values.big]
variable = "big"
accept = ["text/csv", "application/json"]
"""


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_an_export_records_declared_values_beside_the_controls_it_sets(
    tmp_path: Path,
) -> None:
    notebook = states_notebook_in(tmp_path)
    notebook.write_text(
        STATES_NOTEBOOK.replace("\n\nif __name__", BIG_CELL + "\n\nif __name__"),
        encoding="utf-8",
    )
    view = tmp_path / "studio" / "choices" / "states"
    manifest = view / "view.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + DECLARED_VALUES, encoding="utf-8"
    )
    (view / "index.html").write_text(
        STATES_DOCUMENT.replace(
            '<span id="table"',
            '<span id="size" mo-value="size"></span>'
            '<span id="big" mo-value="big"></span><span id="table"',
        ),
        encoding="utf-8",
    )
    output = tmp_path / "site"
    state_directory = tmp_path / "state"

    completed = subprocess.run(
        export_states(notebook, output, state_directory),
        env=environment(state_directory),
        capture_output=True,
        check=False,
        timeout=240,
    )

    assert completed.returncode == 0, completed.stderr.decode()
    recording = open_recording(output)
    recording.verify()
    assert len(recording.states) == 6
    shown: dict[tuple[object, object], tuple[bytes, bytes | None]] = {}
    for entry in recording.states:
        state = recording.state(entry.inputs)
        big = state.read_meta("big")
        assert big is None or big.media.mimetype == "application/json"
        shown[(entry.inputs["color"], entry.inputs["size"])] = (
            state.read("size").bytes,
            None if big is None else state.read("big").bytes,
        )
    assert shown == {
        ((color,), size): (f'"{color} {size}"'.encode(), b"30" if size == 3 else None)
        for color in ("red", "blue")
        for size in (1, 2, 3)
    }
    values = recording.extension("org.marimo.studio.values")
    assert values is not None
    assert isinstance(values.data, Mapping)
    names = values.data["names"]
    assert isinstance(names, tuple)
    assert {"big", "size", "picked", "table"} <= set(names)


UNSHOWN_CONTROLS = """

@app.cell
def neighbors(mo):
    import anywidget
    import traitlets

    class Counter(anywidget.AnyWidget):
        _esm = "export default { render() {} };"
        count = traitlets.Int(0).tag(sync=True)

    size = mo.ui.slider(1, 3, value=1, label="Size")
    mo.hstack([size, mo.ui.anywidget(Counter())])
    return (size,)


@app.cell
def unrendered(mo):
    color = mo.ui.dropdown(["red", "blue"], value="red", label="Color")
    return (color,)
"""


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_an_export_sets_controls_its_page_does_not_show_and_records_no_other_widget(
    tmp_path: Path,
) -> None:
    notebook = states_notebook_in(tmp_path)
    before, choices = STATES_NOTEBOOK.split("\n\n@app.cell\ndef choices(mo):")
    _, after = choices.split("return color, size\n")
    notebook.write_text(before + UNSHOWN_CONTROLS + after, encoding="utf-8")
    page = tmp_path / "studio" / "choices" / "states" / "index.html"
    page.write_text(
        STATES_DOCUMENT.replace('<marimo-cell name="choices"></marimo-cell>', ""),
        encoding="utf-8",
    )
    output = tmp_path / "site"
    state_directory = tmp_path / "state"

    completed = subprocess.run(
        export_states(notebook, output, state_directory, WIDGET_MARIMO),
        env=environment(state_directory),
        capture_output=True,
        check=False,
        timeout=240,
    )

    assert completed.returncode == 0, completed.stderr.decode()
    recording = open_recording(output)
    picked = {
        (entry.inputs["color"], entry.inputs["size"]): recording.state(entry.inputs)
        .read("picked")
        .bytes
        for entry in recording.states
    }
    assert picked == {
        ((color,), size): f'"{color} {size}"'.encode()
        for color in ("red", "blue")
        for size in (1, 2, 3)
    }
    for entry in recording.states:
        widgets = recording.state(entry.inputs).snapshot().widgets
        assert widgets is not None
        assert list(widgets.models) == []


@posix
@pytest.mark.anyio
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
async def test_an_export_starts_its_own_host_beside_one_that_serves_the_notebook(
    tmp_path: Path,
) -> None:
    notebook = states_notebook_in(tmp_path)
    output = tmp_path / "site"
    state_directory = tmp_path / "state"

    # A host another client started, as `marimo-studio open` leaves running,
    # publishes a record that discovery finds for the same notebook.
    async with (
        start_upstream(
            notebook,
            command=KERNEL_MARIMO,
            environment=environment(state_directory),
            copy=False,
        ),
    ):
        completed = await anyio.run_process(
            export_states(notebook, output, state_directory),
            env=environment(state_directory),
            check=False,
        )

    assert completed.returncode == 0, completed.stderr.decode()
    assert open_recording(output).inputs == {
        "color": "control",
        "size": "control",
    }
    assert processes_of(state_directory) == []


CACHED_NOTEBOOK = """# /// script
# [tool.marimo-studio]
# default = "states"
# ///

import marimo

app = marimo.App()


@app.cell
def setup():
    import marimo as mo
    import pandas as pd

    return mo, pd


@app.cell
def shared(pd):
    table = pd.DataFrame({"x": list(range(1000))})
    return (table,)


@app.cell
def choices(mo):
    size = mo.ui.slider(1, 3, value=1, label="Size")
    color = mo.ui.dropdown(["red", "blue"], value="red", label="Color")
    mo.hstack([size, color])
    return color, size


@app.cell
def picked_out(color, size):
    with open(RUNS, "a", encoding="utf-8") as runs:
        runs.write(f"{color.value} {size.value}\\n")
    picked = f"{color.value} {size.value}"
    return (picked,)


if __name__ == "__main__":
    app.run()
"""


@dataclass(frozen=True)
class CachedExports:
    """Three exports of one states view: two with marimo's cell cache on,
    then one with it off."""

    notebook: Path
    cold: Path
    warm: Path
    uncached: Path
    runs_after_cold: list[str]
    runs_after_warm: list[str]
    runs_after_uncached: list[str]


def values_by_state(output: Path) -> dict[str, list[tuple[object, ...]]]:
    """What the page reads in each recorded state, by its inputs: each read's
    pointer, accept list, media type, and bytes."""
    recording = open_recording(output)
    values: dict[str, list[tuple[object, ...]]] = {}
    for entry in recording.states:
        state = recording.state(entry.inputs)
        values[canonical_json_bytes(entry.inputs).decode()] = sorted(
            (
                (info.pointer, info.accept, info.media.mimetype, value.bytes)
                for info, value in reads_in(state).values()
            ),
            key=repr,
        )
    return values


@pytest.fixture(scope="module")
def cached_exports(tmp_path_factory: pytest.TempPathFactory) -> CachedExports:
    root = tmp_path_factory.mktemp("cached")
    runs = root / "runs.log"
    author = root / "author"
    author.mkdir()
    notebook = states_notebook_in(author)
    notebook.write_text(
        CACHED_NOTEBOOK.replace("RUNS", repr(str(runs))), encoding="utf-8"
    )
    state_directory = root / "state"

    def export(output: Path, *marimo_arguments: str) -> list[str]:
        completed = subprocess.run(
            [
                *export_states(notebook, output, state_directory),
                "--",
                *marimo_arguments,
            ],
            env=environment(state_directory),
            capture_output=True,
            check=False,
            timeout=240,
        )
        assert completed.returncode == 0, completed.stderr.decode()
        assert processes_of(state_directory) == []
        return runs.read_text(encoding="utf-8").splitlines()

    return CachedExports(
        notebook,
        root / "cold",
        root / "warm",
        root / "uncached",
        export(root / "cold", "--config", "runtime.cache_cells=true"),
        export(root / "warm", "--config", "runtime.cache_cells=true"),
        export(root / "uncached"),
    )


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_a_second_export_restores_each_state_from_the_cell_cache(
    cached_exports: CachedExports,
) -> None:
    states = sorted(
        f"{color} {size}" for color in ("red", "blue") for size in (1, 2, 3)
    )

    assert sorted(cached_exports.runs_after_cold) == states
    assert cached_exports.runs_after_warm == cached_exports.runs_after_cold


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_an_export_leaves_the_notebooks_session_file_alone(
    cached_exports: CachedExports,
) -> None:
    folder = cached_exports.notebook.parent

    assert not (folder / "__marimo__" / "session").exists()


@posix
@pytest.mark.marimo_host
@pytest.mark.xdist_group("marimo-host")
def test_recorded_values_are_equal_with_the_cell_cache_off(
    cached_exports: CachedExports,
) -> None:
    computed = cached_exports.runs_after_uncached[len(cached_exports.runs_after_warm) :]
    uncached = values_by_state(cached_exports.uncached)

    assert set(computed) == set(cached_exports.runs_after_cold)
    assert values_by_state(cached_exports.warm) == uncached
    assert values_by_state(cached_exports.cold) == uncached
