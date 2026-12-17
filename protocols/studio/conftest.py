"""Run Studio's conformance tests with marimo's helpers from the pinned checkout.

The tests import `contract` and `generate` as they would inside marimo's
`protocols/host`. Here `generate.openapi` prints Studio's document, so
`openapi(experimental=True)` includes Studio's operations.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECKOUT = ROOT / ".cache" / "marimo"
REVISION = json.loads((ROOT / "package.json").read_text())["marimo"]["revision"]
HEAD = CHECKOUT / ".git" / "HEAD"

if not HEAD.is_file() or HEAD.read_text().strip() != REVISION:
    raise pytest.UsageError(f"Run `pnpm bootstrap` to check out marimo {REVISION}.")

sys.path[:0] = [
    str(CHECKOUT / "protocols" / "host" / "conformance"),
    str(CHECKOUT / "protocols" / "host"),
]

import generate

generate.OPENAPI = ROOT / "packages" / "protocol" / "scripts" / "openapi.ts"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    here = Path(__file__).parent
    for item in items:
        if item.path.is_relative_to(here):
            item.add_marker(pytest.mark.marimo_checkout)
