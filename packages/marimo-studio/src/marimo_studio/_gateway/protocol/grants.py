"""Decide which operations a client reaches and which ones records advertise.

The gateway returns `501 unsupported-operation` when the host cannot serve
an operation, then `403 forbidden` when the client's grant or the notebook's
permissions exclude it. A native overlay uses its own notebook permission.
An emulated overlay uses the permission for its backend operation.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass

import msgspec

from marimo_studio._host import operations
from marimo_studio._host.errors import Problem
from marimo_studio._host.grant import Grant
from marimo_studio._host.operations import ROUTE_BY_OPERATION, Operation
from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import ROUTES, Route

STREAMS = frozenset({operations.EVENTS, operations.NOTEBOOK_EVENTS})
"""Every host serves its event streams. They appear in no `operations` list."""

STABLE = frozenset(
    operation
    for operation in ROUTE_BY_OPERATION
    if not operation.startswith("studio.") and operation not in STREAMS
)
"""The stable operations the gateway forwards when the upstream host offers them."""

WIDGETS = frozenset({operations.WIDGET_READ, operations.WIDGET_SEND})
_SCRATCH = frozenset({operations.VALUE_READ, operations.LENS_READ})

# A served and granted `runtime.run` or `runtime.execute` also permits
# interrupting the runtime and cancelling its runs.
_IMPLIED = {
    operations.RUNTIME_INTERRUPT: frozenset(
        {operations.RUNTIME_RUN, operations.RUNTIME_EXECUTE}
    ),
    operations.RUNTIME_CANCEL: frozenset(
        {operations.RUNTIME_RUN, operations.RUNTIME_EXECUTE}
    ),
}

# The media route has no operation of its own. A handle exists only for a
# client permitted to read values, so that operation authorizes the route.
_UNNAMED = {
    (
        "GET",
        "/notebooks/{notebook_id}/studio/media/{media_id}",
    ): operations.VALUE_READ
}
_UNMAPPED = {
    (route.method, route.path) for route in ROUTES if route.operation is None
} - _UNNAMED.keys()
if _UNMAPPED:
    raise LookupError(f"No operation authorizes the routes {sorted(_UNMAPPED)}")


def operation_of(route: Route) -> Operation:
    """The operation that authorizes a request to `route`."""
    if route.operation is None:
        return _UNNAMED[(route.method, route.path)]
    return Operation(route.operation)


def serves(capabilities: Iterable[Operation]) -> frozenset[Operation]:
    """Every operation a gateway with these capability operations serves."""
    return STREAMS | STABLE | frozenset(capabilities)


class NotebookPermissions(msgspec.Struct, frozen=True):
    """The notebook record fields that authorize operations."""

    id: str
    operations: tuple[str, ...]
    path: str | None = None


class NotebookPermissionsMessage(msgspec.Struct, frozen=True):
    notebook: NotebookPermissions


@dataclass(frozen=True)
class Access:
    """What one client reaches through the gateway.

    `offered` holds the operations the upstream host advertises in its `host`
    record. `extended` holds the operations of the composed capabilities.
    """

    offered: frozenset[str]
    extended: frozenset[Operation]
    grant: Grant

    @classmethod
    def of(
        cls,
        offered: Collection[str],
        extended: Iterable[Operation],
        grant: Grant,
    ) -> Access:
        return cls(frozenset(offered), frozenset(extended), grant)

    def _available(
        self, operation: Operation, notebook: NotebookPermissions | None
    ) -> bool:
        if operation in STREAMS:
            return True
        # An offered overlay is authoritative even when the notebook denies it.
        if operation in STABLE or operation in self.offered:
            return operation in self.offered and (
                notebook is None or operation in notebook.operations
            )
        if operation in WIDGETS:
            return notebook is None or notebook.path is not None
        return operation in _SCRATCH and self._available(
            operations.RUNTIME_EXECUTE, notebook
        )

    def _served(self, operation: Operation) -> bool:
        return (
            operation in STREAMS | STABLE | self.extended
            and self._available(operation, None)
            and (operation != operations.LENS_READ or all(map(self._served, WIDGETS)))
        )

    def check(
        self, operation: Operation, notebook: NotebookPermissions | None = None
    ) -> Problem | None:
        """Authorize `operation` first at the host, then for the client and notebook."""
        accepted = _IMPLIED.get(operation, frozenset({operation}))
        served = [option for option in accepted if self._served(option)]
        if not served:
            return protocol.UnsupportedOperationProblem(
                detail=f"Studio does not offer {operation}"
            )
        if not any(
            self.grant.allows(option) and self._available(option, notebook)
            for option in served
        ) or (
            operation == operations.LENS_READ
            and any(self.check(widget, notebook) is not None for widget in WIDGETS)
        ):
            return protocol.ForbiddenProblem(
                detail=f"This client may not call {operation}"
            )
        return None

    def narrow(
        self,
        kind: str,
        advertised: Iterable[str],
        notebook: NotebookPermissions | None = None,
    ) -> tuple[str, ...]:
        """The `operations` of a `host`, `project`, or `notebook` record.

        An advertised operation stays exactly when the gateway forwards it
        and `check` allows it, in its advertised order. Capability operations
        follow on `host` and `notebook` records. A project's operations
        concern the project itself, such as `notebook.create`, so it gains
        none.
        """
        known = STABLE if kind == "project" else STABLE | self.extended
        candidates = [operation for operation in advertised if operation in known]
        if kind != "project":
            candidates.extend(sorted(self.extended))
        return tuple(
            operation
            for operation in dict.fromkeys(candidates)
            if self.check(Operation(operation), notebook) is None
        )
