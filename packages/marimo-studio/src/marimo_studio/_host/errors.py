"""Errors a call to a host raises, split by what the caller may do next.

A `Rejected` call reached the host and was refused: the work did not happen,
so the caller retires its request key and never retries automatically. An
`Uncertain` call may or may not have been applied: the caller may retry with
the same request key, and the host returns the original result if it did.
An `Unauthorized` call was refused for Studio's own token, so no client of
the gateway can fix it with its own credential. A `Refused` request never
reached the host: Studio answers it with the problem its class names.
"""

from __future__ import annotations

from typing import TypeAlias

import msgspec
from msgspec import UNSET, UnsetType

from marimo_studio._protocol import protocol


class ValueProblem(msgspec.Struct, frozen=True, omit_defaults=True):
    """A value read's problem with the members a failed read names: where
    in the selected value it failed (`path`), the failing type
    (`value_type`), the types the read asked for (`accept`), the types the
    value has (`available`), and the rule or transform to add (`fix`)."""

    type: str
    title: str
    status: int
    detail: str | UnsetType = UNSET
    path: str | UnsetType = UNSET
    value_type: str | UnsetType = UNSET
    accept: tuple[str, ...] | UnsetType = UNSET
    available: tuple[str, ...] | UnsetType = UNSET
    fix: str | UnsetType = UNSET


Problem: TypeAlias = protocol.Problem | protocol.UnknownProblem | ValueProblem
_VALUE_FAILURES = frozenset(
    {"not-acceptable", "nondeterministic", "too-large", "read-failed"}
)


def value_failure(code: str) -> str | None:
    """The problem type Studio gives a value read that failed with
    marimo-export's error `code`, or None for a failure marimo names."""
    return f"urn:marimo-studio:problem:{code}" if code in _VALUE_FAILURES else None


PROBLEM_JSON = "application/problem+json"


class HostError(Exception):
    """A host call failed."""


def _described(problem: Problem) -> str:
    """The problem's status and title, with its detail."""
    text = f"{problem.status} {problem.title}"
    return f"{text}: {problem.detail}" if isinstance(problem.detail, str) else text


class Rejected(HostError):
    """The host answered with a problem whose status is below 500."""

    def __init__(self, problem: Problem) -> None:
        super().__init__(_described(problem))
        self.problem = problem


class Uncertain(HostError):
    """The host may or may not have applied the request."""


class Unreachable(Uncertain):
    """No protocol answer: the connection failed or broke, the host answered
    with a server error, or the answer was not the host protocol.

    `problem` holds the host's problem when it answered with a server error.
    """

    def __init__(self, message: str, problem: Problem | None = None) -> None:
        super().__init__(message)
        self.problem = problem


class TimedOut(Uncertain):
    """The host did not answer, or a stream stayed silent, within its deadline."""


class Unauthorized(HostError):
    """The host refused Studio's own credential with `401`.

    Studio is the host's client, so the refusal concerns Studio's token,
    never the credential of a client in front of the gateway. The work did
    not happen, and a retry succeeds once Studio holds a token the host
    accepts.
    """


class Unsupported(HostError):
    """The connection cannot perform the operation, such as an editor route on a
    connection that holds only the host bearer token."""


class Closed(HostError):
    """The connection was closed by its owner. Every later call raises this."""


class Full(HostError):
    """Every reader runtime is in use and no other may start."""


class Refused(HostError):
    """Studio refused a request itself, as the problem its subclass names."""


class Invalid(Refused):
    """The request is malformed: `invalid-request`."""


class Forbidden(Refused):
    """The client may not make the request: `forbidden`."""


class NotFound(Refused):
    """The request names something that does not exist: `not-found`."""


class FileTooLarge(Refused):
    """The requested file exceeds the gateway's read limit."""


class Conflict(Refused):
    """The current state does not allow the request: `conflict`."""


class NoRuntime(Conflict):
    """The request needs a runtime the notebook does not have: `no-runtime`."""


def problem_error(status: int, content_type: str | None, body: bytes) -> HostError:
    """Classify a host answer with status 400 or above.

    A `401` is `Unauthorized`, whatever its body. Another problem below 500
    is a `Rejected` call. A server error, a body that is not a problem, and a
    problem whose status disagrees with the response's leave the outcome
    unknown.
    """
    if status == 401:
        return Unauthorized("The host refused Studio's token")
    problem = _problem(content_type, body)
    if problem is None:
        return Unreachable(f"The host answered {status} without a problem")
    if problem.status != status:
        return Unreachable(
            f"The host answered {status} with a {problem.status} problem", problem
        )
    if status >= 500:
        return Unreachable(f"The host failed with {_described(problem)}", problem)
    return Rejected(problem)


def _problem(content_type: str | None, body: bytes) -> Problem | None:
    if (content_type or "").split(";")[0].strip().lower() != PROBLEM_JSON:
        return None
    try:
        return msgspec.json.decode(body, type=protocol.Problem)
    except msgspec.ValidationError:
        pass
    except msgspec.DecodeError:
        return None
    try:
        return msgspec.json.decode(body, type=protocol.UnknownProblem)
    except msgspec.DecodeError:
        return None
