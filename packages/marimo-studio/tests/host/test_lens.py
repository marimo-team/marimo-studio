"""Which widget models Studio recognizes as a Lens."""

from __future__ import annotations

import pytest

from marimo_studio._host.lens import is_lens


@pytest.mark.parametrize(
    ("state", "found"),
    [
        ({"_display": {"schema": "marimo-lens.display/1", "lens": "a"}}, True),
        ({"_lens_id": "a", "count": 1}, True),
        ({"_display": {"schema": "marimo-lens.display/2", "lens": "a"}}, False),
        ({"_display": "marimo-lens.display/1"}, False),
        ({"_display": None, "_lens_id": None}, False),
        ({}, False),
        (None, False),
    ],
)
def test_a_lens_announces_itself_in_its_state(state: object, found: bool) -> None:
    assert is_lens(state) is found
