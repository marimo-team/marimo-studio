"""What one client, such as a view, may do on a host, and what it sees.

A view lists capability words in its `view.toml`. `GRANTED_BY` is the one
place that turns a word into protocol operations, and `Grant.for_view`
builds a view's grant from its words, the values it declares, and the cells
its page shows. Every view holds `VIEW_BASE`. A view that may drive widgets
may also read the notebook's Lens dock, a widget it drives through those
operations. The word `code` grants no operation: it lets the view's streams
carry cell source.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Literal, get_args

from marimo_studio._host import operations
from marimo_studio._host.operations import Operation
from marimo_studio._host.values import NO_VALUES, Values

ViewCapability = Literal["values", "controls", "run", "edit", "execute", "code"]
"""A word in the `capabilities` list of a view's `view.toml`."""

VIEW_CAPABILITIES: tuple[ViewCapability, ...] = get_args(ViewCapability)

GRANTED_BY: Mapping[ViewCapability, frozenset[Operation]] = MappingProxyType(
    {
        "values": frozenset({operations.VALUE_READ}),
        "controls": frozenset({operations.WIDGET_SEND}),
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
        "code": frozenset(),
    }
)
"""The operations each capability word grants a view."""

WHOLE = frozenset({operations.NOTEBOOK_EDIT, operations.RUNTIME_EXECUTE})
"""The operations that let a client change or run the notebook's code. A
client holding one can obtain anything the notebook holds, so its streams
carry the notebook as the host sends it."""

VIEW_STREAMS = frozenset({operations.EVENTS, operations.NOTEBOOK_EVENTS})
"""The catalog stream and the notebook's stream."""

VIEW_BASE = VIEW_STREAMS | {operations.WIDGET_READ}
"""What every view may do: open the streams, which carry every cell's
output, and read widget state, so a control in a cell the view shows renders
at the value the runtime holds. Changing that value takes `controls`."""

DOCK = frozenset({operations.LENS_READ})
"""What a view with `controls` gains: the notebook's Lens dock, which only
`open` serves."""

VIEW_OPERATIONS = VIEW_BASE.union(*GRANTED_BY.values(), DOCK)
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
    """The operations a client may use, the values it may read by name, and
    what of the notebook's content its streams carry.

    `cells` names the cells whose results reach the client, their output,
    console, inputs, and error text, or is None for every cell. `code` says
    whether cell source and tracebacks reach it. A grant that holds an
    operation of `WHOLE` sees the notebook as the host sends it, whatever
    `cells` and `code` say.
    """

    operations: frozenset[Operation]
    values: Values = NO_VALUES
    cells: frozenset[str] | None = frozenset()
    code: bool = False

    @classmethod
    def for_view(
        cls,
        capabilities: Iterable[ViewCapability],
        values: Values = NO_VALUES,
        cells: frozenset[str] | None = frozenset(),
    ) -> Grant:
        """The grant of a view with these capability words and values, whose
        page shows `cells`, with `DOCK` when the words grant `controls`."""
        words = tuple(capabilities)
        granted = set(VIEW_BASE)
        for capability in words:
            granted |= GRANTED_BY[capability]
        if GRANTED_BY["controls"] <= granted:
            granted |= DOCK
        return cls(frozenset(granted), values, cells, "code" in words)

    @property
    def whole(self) -> bool:
        """Whether the client sees the notebook as the host sends it."""
        return not self.operations.isdisjoint(WHOLE)

    def within(self, operations: frozenset[str]) -> Grant:
        """This grant with only the operations `operations` lists."""
        return replace(self, operations=self.operations & operations)

    def naming(self, capabilities: Iterable[ViewCapability]) -> Grant:
        """This grant, keeping only what `capabilities` also grant a view."""
        named = Grant.for_view(capabilities)
        return replace(
            self,
            operations=self.operations & named.operations,
            code=self.code and named.code,
        )

    def reading(self, names: Iterable[str]) -> Grant:
        """This grant, also reading every selector of each variable `names`
        lists, as an input driver reads a control."""
        roots = frozenset(names)
        if not roots:
            return self
        return replace(
            self,
            operations=self.operations | {operations.VALUE_READ},
            values=self.values.reading(roots),
        )

    def shows(self, cell: str | None) -> bool:
        """Whether the results of the cell named `cell` reach the client. A
        cell with no name a page can select, None or `_`, shows only to a
        grant that shows every cell."""
        if self.whole or self.cells is None:
            return True
        return cell is not None and cell != "_" and cell in self.cells

    def allows(self, operation: str) -> bool:
        return operation in self.operations

    def narrow(self, operations: Iterable[str]) -> tuple[str, ...]:
        """Keep the granted members of an advertised `operations` list, in order."""
        return tuple(operation for operation in operations if self.allows(operation))
