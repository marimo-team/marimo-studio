"""Decide which operations a client reaches and which ones records advertise.

The gateway serves an operation when it forwards it to the upstream host or
a composed capability serves it. A client reaches an operation the gateway
serves and its grant names. The checks run in the reference host's order:
`501 unsupported-operation` for an operation the gateway does not serve,
then `403 forbidden` for one outside the grant. The upstream host or the
capability then validates the request itself.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass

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
        cls, offered: Collection[str], extended: Iterable[Operation], grant: Grant
    ) -> Access:
        return cls(frozenset(offered), frozenset(extended), grant)

    def _served(self, operation: str) -> bool:
        return (
            operation in STREAMS
            or operation in self.extended
            or (operation in STABLE and operation in self.offered)
        )

    def check(self, operation: Operation) -> Problem | None:
        """The problem that refuses `operation`, or None to allow it."""
        accepted = _IMPLIED.get(operation, frozenset({operation}))
        served = [option for option in accepted if self._served(option)]
        if not served:
            return protocol.UnsupportedOperationProblem(
                detail=f"Studio does not offer {operation}"
            )
        if not any(self.grant.allows(option) for option in served):
            return protocol.ForbiddenProblem(
                detail=f"This client may not call {operation}"
            )
        return None

    def narrow(self, kind: str, advertised: Iterable[str]) -> tuple[str, ...]:
        """The `operations` of a `host`, `project`, or `notebook` record.

        An advertised operation stays exactly when the gateway forwards it
        and `check` allows it, in its advertised order. Capability operations
        follow on `host` and `notebook` records. A project's operations
        concern the project itself, such as `notebook.create`, so it gains
        none.
        """
        candidates = [operation for operation in advertised if operation in STABLE]
        if kind != "project":
            candidates.extend(sorted(self.extended))
        return tuple(
            operation
            for operation in dict.fromkeys(candidates)
            if self.check(Operation(operation)) is None
        )
