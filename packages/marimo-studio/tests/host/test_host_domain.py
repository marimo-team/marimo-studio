"""Grants, request keys, and operation routes that host code shares."""

from __future__ import annotations

import pytest

from marimo_studio._host import operations
from marimo_studio._host.grant import (
    VIEW_CAPABILITIES,
    Grant,
    ViewCapability,
    parse_view_capabilities,
)
from marimo_studio._host.keys import is_own, new_key


def test_a_grant_narrows_advertised_operations_in_their_order() -> None:
    grant = Grant(frozenset({operations.RUNTIME_RUN, operations.RUNTIME_START}))

    narrowed = grant.narrow(
        ["notebook.edit", "runtime.start", "runtime.run", "studio.widget.send"]
    )

    assert narrowed == ("runtime.start", "runtime.run")


def test_a_grant_refuses_an_operation_it_does_not_name() -> None:
    grant = Grant(frozenset({operations.RUNTIME_RUN}))

    assert (grant.allows("runtime.run"), grant.allows("runtime.execute")) == (
        True,
        False,
    )


def test_studio_recognizes_the_keys_it_minted() -> None:
    assert is_own(new_key())


def test_a_client_key_is_not_studio_s_own() -> None:
    assert not is_own("studio-0000000000000000-client")


def test_minted_keys_are_distinct() -> None:
    assert new_key() != new_key()


def test_an_operation_route_fills_its_path() -> None:
    path = operations.route_path(operations.RUNTIME_EXECUTE, notebook_id="nb-1")

    assert path == "/notebooks/nb-1/runtime/execute"


NEVER_GRANTED = {
    "notebook.create",
    "notebook.update",
    "notebook.delete",
    "notebook.open",
    "runtime.stop",
    "runtime.restart",
}


def test_a_read_only_view_may_open_its_streams_and_read_widget_state() -> None:
    assert Grant.for_view(()).operations == {
        "events",
        "notebook.events",
        "studio.widget.read",
    }


@pytest.mark.parametrize(
    ("capability", "granted"),
    [
        ("values", {"studio.value.read"}),
        ("controls", {"studio.widget.send", "studio.lens.read"}),
        (
            "run",
            {
                "runtime.start",
                "runtime.run",
                "runtime.interrupt",
                "runtime.cancel",
                "input.reply",
            },
        ),
        ("edit", {"notebook.edit", "notebook.save"}),
        ("execute", {"runtime.execute"}),
    ],
)
def test_each_capability_word_grants_its_operations(
    capability: ViewCapability, granted: set[str]
) -> None:
    operations_ = Grant.for_view((capability,)).operations

    assert operations_ == {
        "events",
        "notebook.events",
        "studio.widget.read",
        *granted,
    }


def test_no_capability_grants_notebook_management_or_runtime_lifecycle() -> None:
    every = Grant.for_view(VIEW_CAPABILITIES)

    assert not every.operations & NEVER_GRANTED


def test_reading_control_variables_grants_value_reads_of_their_selectors() -> None:
    grant = Grant.for_view(()).reading(("threshold",))

    assert grant.allows("studio.value.read")
    assert grant.values.resolve("threshold.value") is not None
    assert grant.values.resolve("region") is None


@pytest.mark.parametrize("value", ["run", ["fly"], ["run", "run"], [1]], ids=str)
def test_capability_lists_outside_the_vocabulary_are_rejected(value: object) -> None:
    with pytest.raises(ValueError, match="capabilit"):
        parse_view_capabilities(value)
