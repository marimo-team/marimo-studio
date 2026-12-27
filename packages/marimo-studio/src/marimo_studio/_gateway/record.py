"""The discovery record that publishes the gateway as a host.

Clients find hosts through records in `<marimo state dir>/hosts-v1/`, and
trust one only when the file and its directory are private to the user and
the record names a live process whose start time matches. The writer follows
marimo's own: a 0700 directory, a 0600 file replaced atomically, and removal
at shutdown and at interpreter exit.
"""

from __future__ import annotations

import atexit
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import msgspec
import psutil

from marimo_studio._protocol import protocol


class HostRecordFile:
    """One record naming this process, written by `write` and removed by
    `remove`. `directory` is the `hosts-v1` directory to publish in."""

    def __init__(self, directory: Path, *, name: str, url: str, token: str) -> None:
        started = psutil.Process(os.getpid()).create_time()
        self.record = protocol.HostRecord(
            name=name,
            process=protocol.Process(
                pid=os.getpid(),
                started_at=datetime.fromtimestamp(started, tz=timezone.utc),
            ),
            token=token,
            url=url,
            version=1,
        )
        self.path = directory / f"{uuid4()}.json"
        self._written = False

    def write(self) -> None:
        """Publish the record, so that no reader sees a partial file."""
        directory = self.path.parent
        directory.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(directory, 0o700)
        data = msgspec.json.format(msgspec.json.encode(self.record))
        # mkstemp creates the file with mode 0600.
        descriptor, temporary = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            try:
                os.write(descriptor, data)
            finally:
                os.close(descriptor)
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        self._written = True
        atexit.register(self.remove)

    def remove(self) -> None:
        """Withdraw the record. Safe to call more than once."""
        if not self._written:
            return
        self._written = False
        atexit.unregister(self.remove)
        self.path.unlink(missing_ok=True)
