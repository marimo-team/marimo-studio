"""The problem the gateway answers for each failed upstream call."""

from __future__ import annotations

import pytest

from marimo_studio._gateway.problems import problem_for
from marimo_studio._host.errors import (
    Closed,
    HostError,
    Rejected,
    TimedOut,
    Unreachable,
    Unsupported,
)
from marimo_studio._protocol import protocol


def test_an_upstream_problem_passes_through_unchanged() -> None:
    upstream = protocol.NoRuntimeProblem(detail="no runtime", instance="/x")

    assert problem_for(Rejected(upstream)) is upstream


def test_an_upstream_server_error_keeps_its_problem() -> None:
    upstream = protocol.InternalProblem(detail="kernel crashed")

    assert problem_for(Unreachable("failed", upstream)) is upstream


@pytest.mark.parametrize(
    "error",
    [Unreachable("refused"), TimedOut("silent"), Closed("closed"), HostError("other")],
    ids=["unreachable", "timed out", "closed", "other"],
)
def test_a_failure_without_an_upstream_problem_is_internal(error: HostError) -> None:
    problem = problem_for(error)

    assert isinstance(problem, protocol.InternalProblem)
    assert problem.status == 500


def test_an_unsupported_connection_is_an_unsupported_operation() -> None:
    problem = problem_for(Unsupported("editor routes"))

    assert isinstance(problem, protocol.UnsupportedOperationProblem)
    assert problem.status == 501
