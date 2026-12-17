"""`NotebookFiles`: read the files a notebook's host serves.

An output file is a virtual `@file/<length>-<name>` file a cell's output
references. A public file is a path below the notebook's `public/`
directory. Reads return the host's Content-Type and the file's bytes.
"""

from __future__ import annotations

from typing import Protocol

from marimo_studio._protocol import protocol


class NotebookFiles(Protocol):
    """Read a notebook's virtual output files and public files.

    Owner: the media `compose`, for as long as the gateway serves. Safe for
    concurrent calls. Both reads return None for a file the host cannot
    supply, and raise `FileTooLarge` above `max_bytes` and `Unsupported`
    without editor access.
    """

    async def read_output_file(
        self, name: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        """Return the Content-Type and bytes of a virtual file by name.

        Return None when the host cannot supply the file at the length encoded
        in its name.
        """
        ...

    async def read_public_file(
        self, notebook_id: protocol.NotebookId, path: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        """Return the Content-Type and bytes of a file in a notebook's public
        directory.

        The path starts with `public/`. Return None for unavailable files.
        """
        ...
