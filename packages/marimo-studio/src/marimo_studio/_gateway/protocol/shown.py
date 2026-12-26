"""The widgets that answers to a view's requests showed its page.

A page shows a control or a widget model in the output of a cell, which the
notebook stream carries, and in the answers `Answered` keeps:

- a value one of its hosts displays, read through `studio.value.read`
- the notebook's Lens dock, read through `studio.lens.read`
- a model that another model it shows names in its state

`disclosure.Results.widgets` combines the two for one grant.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from marimo_studio._host.rendered import Widgets

_REFERENCE = re.compile(r'"(?:anywidget:|IPY_MODEL_)([^"\\]+)"')
"""How a widget's state names another model: anywidget's reference, and the one
ipywidgets writes."""


@dataclass(frozen=True)
class Mounted:
    """The widgets that one output or one value of an execution shows."""

    execution_id: str
    widgets: Widgets


@dataclass
class Answered:
    """What answers to the requests of one surface's clients showed.

    `values` holds the latest answer for each value name, by the id of its
    variable. `lens` holds the models of the latest Lens dock. The dock's
    controls count for nothing, because marimo gives the controls of every
    scratch run the same ids. `inner` holds the models that a model's state
    names, as the latest read and the messages after it said.
    """

    values: dict[str, tuple[str, Mounted]] = field(default_factory=dict)
    lens: frozenset[str] = frozenset()
    inner: dict[str, frozenset[str]] = field(default_factory=dict)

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
        """Learn from one message about `model` which models its state names."""
        if method == "close":
            self.inner.pop(model, None)
            return
        held = frozenset() if method == "open" else self.inner.get(model, frozenset())
        if named := held | references(message):
            self.inner[model] = named
        else:
            self.inner.pop(model, None)


def references(state: object) -> frozenset[str]:
    """The widget models that a model's `state` names."""
    return frozenset(_REFERENCE.findall(json.dumps(state)))
