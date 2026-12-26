"""`ClientFiles`: read notebook files through marimo-export's resource reader.

`MarimoResourceReader` reads `@file/` and `public/` paths from the host's
origin. With editor access, a read carries the host's access token and a
public read names the notebook's file in `X-Notebook-Id`. Output files
declare their byte length in their name, so the reader checks it and refuses
a longer answer. The client bounds reads by a deadline and maps the reader's
failures to Studio's host errors.
"""

from __future__ import annotations

from marimo_export.host import HostClient
from marimo_export.host import HostError as ClientError
from marimo_export.host.experimental import MarimoResourceReader

from marimo_studio._host.errors import (
    Closed,
    FileTooLarge,
    HostError,
    TimedOut,
    Unreachable,
    Unsupported,
)
from marimo_studio._protocol import protocol

CALL_TIMEOUT = 30.0
"""Seconds a file read waits for the host's answer to start, and between two
chunks of it."""


class ClientFiles:
    """A `NotebookFiles` over `client`, through marimo-export's
    `MarimoResourceReader`. Reads require the client's editor access."""

    def __init__(self, client: HostClient) -> None:
        self._client = client
        self._files = MarimoResourceReader(client)

    async def read_output_file(
        self, name: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        return await self._read(None, f"@file/{name}", max_bytes=max_bytes)

    async def read_public_file(
        self, notebook_id: protocol.NotebookId, path: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        if not path.startswith("public/"):
            return None
        return await self._read(notebook_id, path, max_bytes=max_bytes)

    async def _read(
        self, notebook_id: protocol.NotebookId | None, path: str, *, max_bytes: int
    ) -> tuple[str, bytes] | None:
        if not self._client.editor_access:
            raise Unsupported("Notebook files require the host's access token")
        try:
            return await self._files.read_file(
                notebook_id, path, max_bytes=max_bytes, read_timeout=CALL_TIMEOUT
            )
        except ValueError:
            return None
        except ClientError as error:
            if error.code == "too-large" or error.status == 413:
                raise FileTooLarge(
                    f"Notebook files must be at most {max_bytes} bytes"
                ) from error
            if error.code in {"invalid-response", "not-found"}:
                return None
            # marimo answers a public read with 400 when the notebook has no
            # public directory. It starts its answer for an output file before
            # it looks for the file, and breaks it off when it has none, so a
            # host that still answers does not have the file.
            if notebook_id is not None and error.status == 400:
                return None
            if (
                notebook_id is None
                and error.code == "connection-failed"
                and await self._answers()
            ):
                return None
            raise _failure(error) from error

    async def _answers(self) -> bool:
        try:
            await self._client.snapshot(kinds=("host",))
        except ClientError:
            return False
        return True


def _failure(error: ClientError) -> HostError:
    """Studio's error for a transport failure the reader reports."""
    if error.code == "closed":
        return Closed("The connection to the host was closed")
    if error.code == "timeout":
        return TimedOut(f"The host did not answer in time: {error}")
    return Unreachable(f"The host could not be reached: {error}")
