"""Name a notebook by the host that serves it, and a host by its address."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class NotebookRef:
    """A notebook by its host's ID of it. `host` is the name the configuration
    gives the host, or None for a marimo on this machine.

    A person writes the ID as `marimo pair list` prints it, with `HOST/` in
    front for a named host."""

    notebook_id: str
    host: str | None = None

    def __str__(self) -> str:
        return (
            self.notebook_id if self.host is None else f"{self.host}/{self.notebook_id}"
        )

    @classmethod
    def parse(cls, text: str) -> NotebookRef:
        """Read `NOTEBOOK_ID` or `HOST/NOTEBOOK_ID`. Raises `ValueError` for
        other text."""
        host, slash, notebook_id = text.partition("/")
        if not slash:
            host, notebook_id = None, text
        if not notebook_id or host == "":
            raise ValueError(
                f"Expected NOTEBOOK_ID or HOST/NOTEBOOK_ID, received {text!r}"
            )
        return cls(notebook_id, host)


@dataclass(frozen=True)
class HostAddress:
    """Where a host the configuration names answers. Its bearer token stays in
    the environment variable `token_env` or the file `token_file`, which Studio
    reads as it connects."""

    url: str
    token_env: str | None = None
    token_file: Path | None = None
