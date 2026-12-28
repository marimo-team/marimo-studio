"""Start marimo hosts for live tests.

Each host runs `marimo edit` from the release that `MARIMO_VERSION` names, or
from the one the browser build uses, through `uv run`, with a
private `XDG_STATE_HOME`, so its discovery record never reaches the user's state
directory. Tests check that no process they started survives.
"""

from __future__ import annotations

import html
import os
import re
from pathlib import Path

import psutil

REPOSITORY = Path(__file__).resolve().parents[3]
# The catalog names the release that the browser build takes from marimo.
CATALOG = (REPOSITORY / "pnpm-workspace.yaml").read_text()
VERSION = (
    os.environ.get("MARIMO_VERSION")
    or re.findall(r'"@marimo-team/frontend": (\S+)', CATALOG)[0]
)
MARIMO = ("uv", "run", "--no-project", "--with", f"marimo=={VERSION}", "marimo")
# A kernel that holds tables and figures.
KERNEL_MARIMO = (
    *MARIMO[:-1],
    *("--with", "matplotlib", "--with", "pandas", "--with", "pyarrow"),
    "marimo",
)
SMALL = """import marimo

app = marimo.App()


@app.cell
def answer():
    value = 40 + 2
    value
    return (value,)


if __name__ == "__main__":
    app.run()
"""


def environment(state: Path) -> dict[str, str]:
    # The host runs in its own uv environment, not the one running the tests.
    inherited = {
        name: value for name, value in os.environ.items() if name != "VIRTUAL_ENV"
    }
    return {**inherited, "XDG_STATE_HOME": str(state)}


def processes_of(state: Path) -> list[int]:
    """Processes started with `state` as their state directory."""
    found = []
    for process in psutil.process_iter():
        try:
            if process.environ().get("XDG_STATE_HOME") == str(state):
                found.append(process.pid)
        # On macOS, psutil raises SystemError for a process whose environment
        # the system protects. Every process a test starts is readable.
        except (psutil.Error, SystemError):
            continue
    return found


def records_in(state: Path) -> list[Path]:
    """The records marimo and Studio publish below `state`."""
    return sorted(state.glob("marimo*/hosts-v1/*.json"))


# Cells a notebook adds to the values kit's cells: a figure, a
# 1,000,000-row DataFrame, and a cell tests run again.
VALUE_CELLS = (
    (
        "import matplotlib\n"
        "matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "figure, axes = plt.subplots()\n"
        "axes.plot([1, 3, 2])",
        ("axes", "figure", "matplotlib", "plt"),
    ),
    (
        "import pandas as pd\n"
        "big = pd.DataFrame({'a': range(1_000_000), 'b': [0.5] * 1_000_000,"
        " 'c': range(1_000_000)})",
        ("big", "pd"),
    ),
    ("produced = {'n': 1}", ("produced",)),
)


# A kernel that runs the widgets kit's notebook.
WIDGET_MARIMO = (
    *MARIMO[:-1],
    *("--with", "anywidget", "--with", "pandas"),
    "marimo",
)


def widget_ids(outputs: dict[str, str]) -> tuple[str, str, str]:
    """The slider's element id, the counter's model id, and the table's
    element id, from the outputs of the widgets kit's cells by cell name."""
    slider = re.search(r"object-id='([^']+)'[^>]*><marimo-slider", outputs["filters"])
    model = re.search(r"data-model-id='([^']+)'", outputs["counter_def"])
    table = re.search(r"object-id='([^']+)'[^>]*><marimo-table", outputs["table_cell"])
    assert slider and model and table, outputs
    return slider[1], html.unescape(model[1]).strip('"'), table[1]
