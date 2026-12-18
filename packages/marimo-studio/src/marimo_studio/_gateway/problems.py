"""Problems the gateway answers, as `application/problem+json`."""

from __future__ import annotations

import msgspec

from marimo_studio._host.capability import Send
from marimo_studio._host.errors import (
    PROBLEM_JSON,
    Closed,
    Conflict,
    FileTooLarge,
    Forbidden,
    Full,
    HostError,
    Invalid,
    NoRuntime,
    NotFound,
    Problem,
    Rejected,
    TimedOut,
    Unauthorized,
    Unreachable,
    Unsupported,
)
from marimo_studio._protocol import protocol


def problem_for(error: HostError) -> Problem:
    """The problem that answers a failed call to the upstream host, or a
    request Studio refused itself.

    A problem the upstream host answered passes through unchanged. A refusal
    of Studio's own token is `502 host-unauthorized`, with no word of the
    host's answer, which addresses the host's own clients. An upstream host
    that does not answer, breaks the connection, or answers outside the
    protocol is `502 host-unavailable`. Studio's own failures are
    `internal`. A 5xx answer tells a client that the outcome is unknown, so
    it keeps its request key and may retry. That holds for an unreachable
    host, a timeout, a connection closed at shutdown, and a reader that
    finds every reader runtime in use.
    """
    match error:
        case Rejected():
            return error.problem
        case Unreachable() if error.problem is not None:
            return error.problem
        case Unauthorized():
            return protocol.UnknownProblem(
                status=502,
                title="Host refused Studio",
                type="urn:marimo-studio:problem:host-unauthorized",
                detail="The notebook's host refused Studio's token.",
            )
        case Unsupported():
            return protocol.UnsupportedOperationProblem(detail=str(error))
        case Invalid():
            return protocol.InvalidRequestProblem(detail=str(error))
        case Forbidden():
            return protocol.ForbiddenProblem(detail=str(error))
        case NotFound():
            return protocol.NotFoundProblem(detail=str(error))
        case NoRuntime():
            return protocol.NoRuntimeProblem(detail=str(error))
        case FileTooLarge():
            return protocol.UnknownProblem(
                status=413,
                title="Content Too Large",
                type="urn:marimo-studio:problem:file-too-large",
                detail=str(error),
            )
        case Conflict():
            return protocol.ConflictProblem(detail=str(error))
        case Unreachable() | TimedOut():
            return protocol.UnknownProblem(
                status=502,
                title="Host unavailable",
                type="urn:marimo-studio:problem:host-unavailable",
                detail="The notebook's host did not answer.",
            )
        case Closed():
            return protocol.InternalProblem(detail="Studio is shutting down")
        case Full():
            return protocol.InternalProblem(detail=str(error))
    return protocol.InternalProblem(detail="Studio failed")


async def send_problem(
    send: Send, problem: Problem, headers: tuple[tuple[bytes, bytes], ...] = ()
) -> None:
    """Answer the request with `problem`, its status, and `headers`."""
    await send(
        {
            "type": "http.response.start",
            "status": problem.status,
            "headers": [
                (b"content-type", PROBLEM_JSON.encode()),
                (b"cache-control", b"no-store"),
                *headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": msgspec.json.encode(problem)})
