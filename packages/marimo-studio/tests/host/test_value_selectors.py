"""The gateway reads the variable and pointer a selector names as the page
runtime compiles them.

A page names a value by a selector such as `report.rows[0]["total"]`, and
the gateway reads that selector's variable at its RFC 6901 pointer. Both
sides read one table of cases.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from marimo_export.values import SelectorError

from marimo_studio._host.values import selector_read

REPOSITORY = Path(__file__).resolve().parents[4]
CASES: list[dict[str, Any]] = json.loads(
    (REPOSITORY / "protocols/studio/values/conformance/cases/selectors.json").read_text(
        encoding="utf-8"
    )
)["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: repr(case["selector"])[:60])
def test_a_selector_reads_the_page_runtime_root_and_pointer(
    case: dict[str, Any],
) -> None:
    if "error" in case:
        with pytest.raises(SelectorError):
            selector_read(case["selector"])
    else:
        read = selector_read(case["selector"])
        assert (read.variable, read.pointer) == (case["root"], case["pointer"])
