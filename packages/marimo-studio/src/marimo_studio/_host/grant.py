"""What one client, such as a view, may do on a host.

A view lists capability words in its `view.toml`. `GRANTED_BY` is the one
place that turns a word into protocol operations, and `Grant.for_view`
builds a view's grant from its words and the values it declares. A view
that may drive widgets may also read the notebook's Lens dock, a widget it
drives through those operations.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, get_args

from marimo_studio._host import operations
from marimo_studio._host.operations import Operation
from marimo_studio._host.values import NO_VALUES, Values

ViewCapability = Literal["values", "controls", "run", "edit", "execute"]
"""A word in the `capabilities` list of a view's `view.toml`."""

VIEW_CAPABILITIES: tuple[ViewCapability, ...] = get_args(ViewCapability)

GRANTED_BY: Mapping[ViewCapability, frozenset[Operation]] = MappingProxyType(
    {
        "values": frozenset({operations.VALUE_READ}),
        "controls": frozenset({operations.WIDGET_SEND, operations.WIDGET_READ}),
        "run": frozenset(
            {
                operations.RUNTIME_START,
                operations.RUNTIME_RUN,
                operations.RUNTIME_INTERRUPT,
                operations.RUNTIME_CANCEL,
                operations.INPUT_REPLY,
            }
        ),
        "edit": frozenset({operations.NOTEBOOK_EDIT, operations.NOTEBOOK_SAVE}),
        "execute": frozenset({operations.RUNTIME_EXECUTE}),
    }
)
"""The operations each capability word grants a view."""

VIEW_STREAMS = frozenset({operations.EVENTS, operations.NOTEBOOK_EVENTS})
"""Every view may open the catalog stream and its notebook's stream."""

DOCK = frozenset({operations.LENS_READ})
"""What a view gains when its grant holds both widget operations: the
notebook's Lens dock, which only `open` serves."""

VIEW_OPERATIONS = VIEW_STREAMS.union(*GRANTED_BY.values(), DOCK)
"""Every operation a view's grant can hold."""

READS = VIEW_STREAMS | {operations.VALUE_READ, operations.WIDGET_READ}
"""The operations that change nothing: the streams, value reads, and widget
state reads."""


def parse_view_capabilities(value: object) -> tuple[ViewCapability, ...]:
    """Read a `capabilities` list, keeping its order.

    Raises `ValueError` for a value that is not a list of distinct words
    from `VIEW_CAPABILITIES`.
    """
    if not isinstance(value, (list, tuple)):
        raise ValueError("capabilities must be a list of capability words")
    words: list[ViewCapability] = []
    for item in value:
        if item not in VIEW_CAPABILITIES:
            raise ValueError(
                f"capabilities lists {item!r}, which is not one of "
                + ", ".join(VIEW_CAPABILITIES)
            )
        if item in words:
            raise ValueError(f"capabilities lists {item!r} more than once")
        words.append(item)
    return tuple(words)


@dataclass(frozen=True)
class Grant:
    """The operations a client may use, and the values it may read by name."""

    operations: frozenset[Operation]
    values: Values = NO_VALUES

    @classmethod
    def for_view(
        cls, capabilities: Iterable[ViewCapability], values: Values = NO_VALUES
    ) -> Grant:
        """The grant of a view with these capability words and values, with
        `DOCK` when the words grant both widget operations."""
        granted = set(VIEW_STREAMS)
        for capability in capabilities:
            granted |= GRANTED_BY[capability]
        if GRANTED_BY["controls"] <= granted:
            granted |= DOCK
        return cls(frozenset(granted), values)

    def within(self, operations: frozenset[str]) -> Grant:
        """This grant with only the operations `operations` lists."""
        return Grant(self.operations & operations, self.values)

    def reading(self, names: Iterable[str]) -> Grant:
        """This grant, also reading every selector of each variable `names`
        lists, as an input driver reads a control."""
        roots = frozenset(names)
        if not roots:
            return self
        return Grant(
            self.operations | {operations.VALUE_READ}, self.values.reading(roots)
        )

    def allows(self, operation: str) -> bool:
        return operation in self.operations

    def narrow(self, operations: Iterable[str]) -> tuple[str, ...]:
        """Keep the granted members of an advertised `operations` list, in order."""
        return tuple(operation for operation in operations if self.allows(operation))
