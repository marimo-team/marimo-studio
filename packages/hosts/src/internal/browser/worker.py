"""The notebook a `browser` page's worker runs, on marimo's in-browser host.

The worker imports this module after it installs marimo, and drives one
`Notebook`. marimo's `PyodideNotebook` serves the notebook stream and the
host operations. The catalog stream comes from the same host's catalog.
"""

import asyncio
import json

import micropip
from marimo._pyodide.bootstrap import create_session, instantiate
from marimo._server.host.events import serialize_event
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


class Notebook:
    """One notebook session in the worker, before its kernel starts."""

    def __init__(self, filename):
        self._filename = filename
        self.session, self.bridge = create_session(
            filename=filename, query_params={}, user_config={}
        )
        self.notebook = self.bridge.notebook
        self._subscriptions = {}
        self._kernel = None

    async def install(self):
        """Install the requirements the notebook's PEP 723 metadata lists.
        The worker installed marimo itself, and a requirement on another
        release would replace it."""
        # Pyodide keeps the notebook in its in-memory filesystem and runs no
        # threads, so the read is a copy that returns at once.
        with open(self._filename, encoding="utf-8") as source:  # noqa: ASYNC230
            listed = self.session.find_packages(source.read())
        requirements = [
            requirement
            for requirement in listed
            if canonicalize_name(Requirement(requirement).name) != "marimo"
        ]
        if requirements:
            await micropip.install(requirements)

    def start(self, load_packages):
        """Register the cells, run them, and start the kernel. Each later run
        first loads the packages its code imports through `load_packages`."""
        self.notebook.set_package_loader(load_packages)
        instantiate(self.session, True)
        self._kernel = asyncio.ensure_future(self.session.start())

    async def subscribe(self, subscription_id, stream, cursor, kinds, run_id, emit):
        """Send the stream's snapshot or replay to `emit`, then its live events."""
        if stream == "notebook" and run_id is None:
            await self.notebook.subscribe(subscription_id, cursor, emit, kinds)
            return
        host = self.notebook.host
        await host.notebook(self.notebook.id)
        wanted = set(kinds.split(",")) if kinds else None
        # The snapshot and the subscription start in the same event loop turn.
        notebook_id = self.notebook.id if stream == "notebook" else None
        if notebook_id is not None:
            self.notebook.refresh()
        initial = host.events(
            cursor, notebook_id=notebook_id, kinds=wanted, run_id=run_id
        )
        self._subscriptions[subscription_id] = host.subscribe(
            lambda event: emit(serialize_event(event)),
            notebook_id=notebook_id,
            kinds=wanted,
            run_id=run_id,
        )
        try:
            for event in initial:
                emit(serialize_event(event))
        except BaseException:
            self.unsubscribe(subscription_id)
            raise

    def unsubscribe(self, subscription_id):
        close = self._subscriptions.pop(subscription_id, None)
        if close is not None:
            close()
        self.notebook.unsubscribe(subscription_id)

    async def call(self, raw):
        """Serve one host operation, as `{"status", "body"}` JSON text."""
        return await self.notebook.call(raw)

    def command(self, raw):
        """Hand a command, such as new control values, to the kernel, and
        answer as `call` does."""
        self.bridge.put_control_request(raw)
        return json.dumps({"status": 202, "body": None})
