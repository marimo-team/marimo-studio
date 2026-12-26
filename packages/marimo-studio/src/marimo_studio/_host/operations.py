"""Operation names and their routes, read from the generated route table.

Each constant names an operation Studio invokes or authorizes. Importing this
module fails when the route table no longer has one of them, so a regenerated
protocol that drops or renames an operation fails at import, not at a request.
"""

from __future__ import annotations

from typing import NewType
from urllib.parse import quote

from marimo_studio._protocol.routes import ROUTES, Route

Operation = NewType("Operation", str)

API_BASE = "/api/marimo/v1"
"""The path below which a host serves the host API, and a view surface below
its view's root."""

ROUTE_BY_OPERATION: dict[Operation, Route] = {
    Operation(route.operation): route for route in ROUTES if route.operation
}


def _named(name: str) -> Operation:
    operation = Operation(name)
    if operation not in ROUTE_BY_OPERATION:
        raise LookupError(f"The route table has no operation {name!r}")
    return operation


EVENTS = _named("events")
NOTEBOOK_EVENTS = _named("notebook.events")
NOTEBOOK_EDIT = _named("notebook.edit")
NOTEBOOK_SAVE = _named("notebook.save")
NOTEBOOK_OPEN = _named("notebook.open")
RUNTIME_START = _named("runtime.start")
RUNTIME_RUN = _named("runtime.run")
RUNTIME_EXECUTE = _named("runtime.execute")
RUNTIME_INTERRUPT = _named("runtime.interrupt")
RUNTIME_CANCEL = _named("runtime.cancel")
INPUT_REPLY = _named("input.reply")
VALUE_READ = _named("studio.value.read")
WIDGET_SEND = _named("studio.widget.send")
WIDGET_READ = _named("studio.widget.read")
LENS_READ = _named("studio.lens.read")


def route_path(operation: Operation, **parameters: str) -> str:
    """Encode each opaque identifier as one URL path segment."""
    return ROUTE_BY_OPERATION[operation].path.format(
        **{name: quote(value, safe="") for name, value in parameters.items()}
    )
