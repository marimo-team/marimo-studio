"""The problem the gateway answers for each failed upstream call."""

from __future__ import annotations

import pytest

from marimo_studio._gateway.problems import problem_for
from marimo_studio._host.errors import (
    Closed,
    HostError,
    Rejected,
    TimedOut,
    Unauthorized,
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
    [Unreachable("refused"), TimedOut("silent")],
    ids=["unreachable", "timed out"],
)
def test_a_host_that_does_not_answer_is_unavailable(error: HostError) -> None:
    problem = problem_for(error)

    assert isinstance(problem, protocol.UnknownProblem)
    assert (problem.status, problem.type) == (
        502,
        "urn:marimo-studio:problem:host-unavailable",
    )


def test_a_refused_studio_token_is_the_host_s_refusal_not_the_client_s() -> None:
    problem = problem_for(Unauthorized("Send the host record's token as a bearer"))

    assert isinstance(problem, protocol.UnknownProblem)
    assert (problem.status, problem.type) == (
        502,
        "urn:marimo-studio:problem:host-unauthorized",
    )
    assert "bearer" not in str(problem.detail)


@pytest.mark.parametrize(
    "error",
    [Closed("closed"), HostError("other")],
    ids=["closed", "other"],
)
def test_studio_s_own_failure_is_internal(error: HostError) -> None:
    problem = problem_for(error)

    assert isinstance(problem, protocol.InternalProblem)
    assert problem.status == 500


def test_an_unsupported_connection_is_an_unsupported_operation() -> None:
    problem = problem_for(Unsupported("editor routes"))

    assert isinstance(problem, protocol.UnsupportedOperationProblem)
    assert problem.status == 501
