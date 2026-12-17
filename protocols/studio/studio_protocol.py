"""Read Studio's OpenAPI document and event streams for its protocol tests."""

import json
import subprocess
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

SCRIPT = Path(__file__).parents[2] / "packages" / "protocol" / "scripts" / "openapi.ts"


@cache
def openapi() -> dict[str, Any]:
    """The document `packages/protocol` prints, with Studio's operations."""
    printed = subprocess.run(
        ["node", str(SCRIPT), "--experimental"], check=True, capture_output=True
    )
    document: dict[str, Any] = json.loads(printed.stdout)
    return document


class Frame(NamedTuple):
    event: str
    data: Any
    id: str | None


def frames(stream: str) -> list[Frame]:
    """The events in the text of a server-sent event stream."""
    blocks = (
        dict(line.split(": ", 1) for line in block.splitlines() if line[0] != ":")
        for block in stream.strip().split("\n\n")
    )
    return [
        Frame(block["event"], json.loads(block["data"]), block.get("id"))
        for block in blocks
        if "data" in block
    ]
