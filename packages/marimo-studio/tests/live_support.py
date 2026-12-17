"""Start marimo hosts of the pinned release for live tests.

Each host runs `marimo edit` from the marimo release that `marimo.version` in
the root `package.json` names, through `uv run`, with a private
`XDG_STATE_HOME`, so its discovery record never reaches the user's state
directory. Tests check that no process they started survives.
"""

from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path

import psutil
import pytest

REPOSITORY = Path(__file__).resolve().parents[3]
VERSION = json.loads((REPOSITORY / "package.json").read_text())["marimo"]["version"]
MARIMO = ("uv", "run", "--no-project", "--with", f"marimo=={VERSION}", "marimo")
# The checkout of that release, which holds marimo's conformance suite.
CHECKOUT = REPOSITORY / ".cache" / "marimo"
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


def require_checkout() -> None:
    if not (CHECKOUT / "protocols" / "host" / "conformance").is_dir():
        pytest.fail("The marimo checkout is not prepared. Run `pnpm bootstrap`.")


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
    directory = state / "marimo" / "hosts-v1"
    return sorted(directory.glob("*.json")) if directory.exists() else []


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
