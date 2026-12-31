"""Recognize [Lens](https://github.com/marimo-team/marimo-lens) among the
widget models a runtime opens.

A Lens announces itself in its model's synced state, so finding one runs no
code in the kernel. `packages/presentation/src/dock/Lifecycle.ts` recognizes
the same states on the page.
"""

from __future__ import annotations

DISPLAY = "marimo-lens.display/1"


def is_lens(state: object) -> bool:
    """Whether a widget model with `state` is a Lens. Lens 0.3 names `DISPLAY`
    in `_display`. Lens 0.2 has the `_lens_id` its browser views share."""
    if not isinstance(state, dict):
        return False
    display = state.get("_display")
    return (
        isinstance(display, dict) and display.get("schema") == DISPLAY
    ) or isinstance(state.get("_lens_id"), str)
