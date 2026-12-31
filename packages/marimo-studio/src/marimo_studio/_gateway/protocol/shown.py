"""The widgets that answers to a view's requests showed its page.

A page shows a control or a widget model in the output of a cell, which the
notebook stream carries, and in what `Answered` keeps:

- the output a cell had before the run it is in, which the host may drop when
  the run starts and the page shows until the cell shows another
- a value one of its elements displays, read through `studio.value.read`
- the notebook's Lens, which the page docks outside its cells
- the result of a function it called on a control it shows, such as the
  content of `mo.lazy` or the next page of a table
- a model that another model it shows names in its state

`disclosure.Results.widgets` combines the two for one grant.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from marimo_studio._host.lens import is_lens
from marimo_studio._host.rendered import Widgets, widgets_returned

_REFERENCE = re.compile(r'"(?:anywidget:|IPY_MODEL_)([^"\\]+)"')
"""How a widget's state names another model: anywidget's reference, and the one
ipywidgets writes."""


@dataclass(frozen=True)
class Mounted:
    """The widgets that one output or one value of an execution shows."""

    execution_id: str
    widgets: Widgets


@dataclass(frozen=True)
class Call:
    """A function call a page made on `control`, as `execution_id` showed it."""

    control: str
    name: str
    execution_id: str


CALLS = 1024
"""The function calls a surface remembers. A page waits for one far shorter
than it takes to make this many."""


@dataclass
class Answered:
    """What one surface's clients still show that a read of the notebook does
    not hold.

    `rendered` holds, by cell id, what the latest completed execution of the
    cell shows, and when that execution was created.
    `values` holds the latest answer for each value name, by the id of its
    variable. `lenses` holds the models that opened as a Lens. A closed one
    stays, since each of the surface's streams has yet to relay its `close`.
    `inner` holds the models that a model's state names, as the latest read and
    the messages after it said. `calls` holds the surface's latest function
    calls by request key, and `returned` what the latest result of each
    function shows.
    """

    rendered: dict[str, tuple[datetime, Mounted]] = field(default_factory=dict)
    values: dict[str, tuple[str, Mounted]] = field(default_factory=dict)
    lenses: set[str] = field(default_factory=set)
    inner: dict[str, frozenset[str]] = field(default_factory=dict)
    calls: dict[str, Call] = field(default_factory=dict)
    returned: dict[tuple[str, str], Mounted] = field(default_factory=dict)

    def render(self, cell: str, created: datetime, mounted: Mounted) -> None:
        """Keep what a completed execution of `cell` shows, unless a later one
        completed, since a resumed stream replays earlier ones."""
        held = self.rendered.get(cell)
        if held is None or held[0] <= created:
            self.rendered[cell] = (created, mounted)

    def call(self, key: str, call: Call) -> None:
        self.calls[key] = call
        if len(self.calls) > CALLS:
            del self.calls[next(iter(self.calls))]

    def answer(self, key: str, value: object) -> None:
        """Learn what the result `value` of the call under `key` shows."""
        if (call := self.calls.get(key)) is not None:
            self.returned[call.control, call.name] = Mounted(
                call.execution_id, widgets_returned(value)
            )

    def within(self, models: Iterable[str]) -> frozenset[str]:
        """`models` and the models inside them, at any depth."""
        found = set(models)
        pending = list(found)
        while pending:
            new = self.inner.get(pending.pop(), frozenset()) - found
            found |= new
            pending.extend(new)
        return frozenset(found)

    def hear(self, model: str, method: str, message: object) -> None:
        """Learn from one message about `model` which models its state names,
        and whether it is a Lens."""
        if method == "close":
            self.inner.pop(model, None)
            return
        if (
            method == "open"
            and isinstance(message, dict)
            and is_lens(message.get("state"))
        ):
            self.lenses.add(model)
        held = frozenset() if method == "open" else self.inner.get(model, frozenset())
        if named := held | references(message):
            self.inner[model] = named
        else:
            self.inner.pop(model, None)


def references(state: object) -> frozenset[str]:
    """The widget models that a model's `state` names."""
    return frozenset(_REFERENCE.findall(json.dumps(state)))
