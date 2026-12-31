"""What a client may call through the gateway, and every `operations` list
the gateway advertises agrees with it.

The gateway answers `501` for an operation it neither forwards nor serves,
whatever the client's grant, and `403` for one it serves outside the grant.
A view docks the notebook's Lens exactly when it drives widgets.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeVar

from hypothesis import given
from hypothesis import strategies as st

from marimo_studio._gateway.protocol.grants import STABLE, Access, NotebookPermissions
from marimo_studio._host.grant import (
    READER_OPERATIONS,
    VIEW_CAPABILITIES,
    VIEW_OPERATIONS,
    Grant,
    ViewCapability,
)
from marimo_studio._host.operations import ROUTE_BY_OPERATION, Operation
from marimo_studio._protocol import protocol

CAPABILITIES = sorted(name for name in ROUTE_BY_OPERATION if name.startswith("studio."))
T = TypeVar("T")


@dataclass(frozen=True)
class Case:
    access: Access
    advertised: list[str]
    """A record's operations: some of what the upstream host offers, in the
    record's order, and an operation this gateway does not know."""


def subsets(names: Sequence[T]) -> st.SearchStrategy[list[T]]:
    """Subsets that hold each name with even odds, so large ones are as
    likely as small ones."""
    return st.lists(st.booleans(), min_size=len(names), max_size=len(names)).map(
        lambda kept: [name for name, keep in zip(names, kept, strict=True) if keep]
    )


@st.composite
def cases(draw: st.DrawFn) -> Case:
    offered = draw(subsets(sorted(STABLE | set(CAPABILITIES))))
    advertised = draw(st.permutations([*offered, "notebook.future"]))
    advertised = [name for name in advertised if name in draw(subsets(advertised))]
    extended = draw(subsets(CAPABILITIES))
    granted = draw(subsets(sorted(VIEW_OPERATIONS)))
    grant = Grant(frozenset(Operation(name) for name in granted))
    access = Access.of(
        offered,
        (Operation(name) for name in extended),
        grant,
    )
    return Case(access, advertised)


STREAMS = frozenset({"events", "notebook.events"})
# Running cells or code permits interrupting and cancelling them: a host
# that offers either accepts both, and a grant that holds either allows both.
PERMITTED_BY = {
    "runtime.interrupt": frozenset({"runtime.run", "runtime.execute"}),
    "runtime.cancel": frozenset({"runtime.run", "runtime.execute"}),
}


@given(cases(), st.sampled_from(sorted(STABLE | STREAMS)))
def test_an_operation_the_gateway_does_not_serve_answers_501_before_403(
    case: Case, name: str
) -> None:
    access = case.access
    alternatives = PERMITTED_BY.get(name, frozenset({name}))
    served = alternatives & (STREAMS | access.offered)
    granted = served & access.grant.operations

    problem = access.check(Operation(name))

    if not served:
        assert isinstance(problem, protocol.UnsupportedOperationProblem), problem
    elif not granted:
        assert isinstance(problem, protocol.ForbiddenProblem), problem
    else:
        assert problem is None


@given(subsets(VIEW_CAPABILITIES))
def test_a_view_docks_the_lens_exactly_when_it_drives_widgets(
    words: list[ViewCapability],
) -> None:
    grant = Grant.for_view(words)

    drives_widgets = {"studio.widget.send", "studio.widget.read"} <= grant.operations
    assert drives_widgets is ("controls" in words)
    assert grant.lens is drives_widgets
    assert not grant.within(READER_OPERATIONS).lens


@given(subsets(VIEW_CAPABILITIES), subsets(VIEW_CAPABILITIES))
def test_a_view_named_with_fewer_words_docks_the_lens_only_if_both_drive_widgets(
    words: list[ViewCapability], named: list[ViewCapability]
) -> None:
    grant = Grant.for_view(words).naming(named)

    assert grant.lens is ("controls" in words and "controls" in named)


@given(cases(), st.sampled_from(["host", "notebook", "project"]))
def test_a_record_lists_only_operations_the_client_may_call(
    case: Case, kind: str
) -> None:
    notebook = (
        NotebookPermissions("nb", tuple(case.advertised), "report.py")
        if kind == "notebook"
        else None
    )
    listed = case.access.narrow(kind, case.advertised, notebook)

    assert len(listed) == len(set(listed))
    for name in listed:
        assert case.access.check(Operation(name), notebook) is None, name


@given(cases(), st.sampled_from(["host", "notebook"]))
def test_a_record_lists_every_advertised_operation_the_client_may_call(
    case: Case, kind: str
) -> None:
    notebook = (
        NotebookPermissions("nb", tuple(case.advertised), "report.py")
        if kind == "notebook"
        else None
    )
    listed = case.access.narrow(kind, case.advertised, notebook)

    reachable = [*case.advertised, *case.access.extended]
    for name in reachable:
        if name in STABLE | case.access.extended:
            allowed = case.access.check(Operation(name), notebook) is None
            assert (name in listed) == allowed, name


@given(cases())
def test_a_project_record_gains_no_capability_operations(case: Case) -> None:
    listed = case.access.narrow("project", case.advertised)

    assert set(listed) <= set(case.advertised)


@given(cases())
def test_a_record_keeps_the_advertised_order(case: Case) -> None:
    listed = case.access.narrow("notebook", case.advertised)

    forwarded = [name for name in listed if name in case.advertised]
    assert forwarded == [name for name in case.advertised if name in forwarded]
