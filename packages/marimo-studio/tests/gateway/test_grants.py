"""Which operations a client reaches through the gateway, and in what order
the gateway refuses the others."""

from __future__ import annotations

import pytest

from marimo_studio._gateway.protocol.grants import Access, operation_of, serves
from marimo_studio._host.grant import Grant
from marimo_studio._host.operations import Operation
from marimo_studio._protocol import protocol
from marimo_studio._protocol.routes import ROUTES


def grant(*names: str) -> Grant:
    return Grant(frozenset(Operation(name) for name in names))


def access(
    offered: tuple[str, ...], granted: Grant, extended: tuple[str, ...] = ()
) -> Access:
    return Access.of(offered, (Operation(name) for name in extended), granted)


def test_an_operation_offered_and_granted_is_allowed() -> None:
    checked = access(("runtime.run",), grant("runtime.run")).check(
        Operation("runtime.run")
    )

    assert checked is None


def test_an_operation_upstream_does_not_offer_is_unsupported() -> None:
    checked = access(("runtime.run",), grant("runtime.run", "notebook.edit")).check(
        Operation("notebook.edit")
    )

    assert isinstance(checked, protocol.UnsupportedOperationProblem)


def test_unsupported_is_answered_before_forbidden() -> None:
    checked = access(("runtime.run",), grant()).check(Operation("notebook.edit"))

    assert isinstance(checked, protocol.UnsupportedOperationProblem)


def test_an_offered_operation_outside_the_grant_is_forbidden() -> None:
    checked = access(("runtime.run", "notebook.edit"), grant("runtime.run")).check(
        Operation("notebook.edit")
    )

    assert isinstance(checked, protocol.ForbiddenProblem)


def test_a_studio_operation_without_its_capability_is_unsupported() -> None:
    everything = grant("studio.value.read", "runtime.execute")

    checked = access(("runtime.execute",), everything).check(
        Operation("studio.value.read")
    )

    assert isinstance(checked, protocol.UnsupportedOperationProblem)


def test_a_composed_capability_can_emulate_its_operation() -> None:
    checked = access(
        ("runtime.execute",),
        grant("studio.value.read"),
        extended=("studio.value.read",),
    ).check(Operation("studio.value.read"))

    assert checked is None


@pytest.mark.parametrize("implied", ["runtime.interrupt", "runtime.cancel"])
@pytest.mark.parametrize("granting", ["runtime.run", "runtime.execute"])
def test_running_code_permits_interrupting_and_cancelling_it(
    implied: str, granting: str
) -> None:
    checked = access((granting,), grant(granting)).check(Operation(implied))

    assert checked is None


def test_streams_need_no_advertised_operation() -> None:
    checked = access((), grant("events", "notebook.events")).check(Operation("events"))

    assert checked is None


def test_the_media_route_is_authorized_by_value_reads() -> None:
    (media,) = (route for route in ROUTES if "/studio/media/" in route.path)

    assert operation_of(media) == "studio.value.read"


def test_the_gateway_serves_every_stable_operation_and_its_capabilities() -> None:
    served = serves([Operation("studio.value.read")])

    assert {"events", "notebook.events", "notebook.edit", "runtime.run"} <= served
    assert "studio.value.read" in served
    assert "studio.widget.send" not in served


def test_narrowing_keeps_the_advertised_order() -> None:
    narrowed = access(
        ("runtime.start", "runtime.run", "notebook.edit"),
        grant("notebook.edit", "runtime.start"),
    ).narrow("notebook", ["runtime.start", "runtime.run", "notebook.edit"])

    assert narrowed == ("runtime.start", "notebook.edit")
