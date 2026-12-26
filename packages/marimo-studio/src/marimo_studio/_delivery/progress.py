"""Report the steps of one static export."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, TypeAlias

StaticHost: TypeAlias = Literal["snapshot", "browser"]
StaticExportStepKind: TypeAlias = Literal[
    "build_started",
    "build_finished",
    "record_started",
    "state_recorded",
    "record_finished",
    "render_started",
    "state_rendered",
    "render_finished",
    "bundle_started",
    "bundle_finished",
]
_STEP_KINDS = frozenset(
    {
        "build_started",
        "build_finished",
        "record_started",
        "state_recorded",
        "record_finished",
        "render_started",
        "state_rendered",
        "render_finished",
        "bundle_started",
        "bundle_finished",
    }
)

_DOING = {
    "build": "Building the page",
    "record": "Running the notebook",
    "recorded": "Recording settings",
    "render": "Rendering documents",
    "rendered": "Rendering documents",
    "bundle": "Writing files",
}


@dataclass(frozen=True, slots=True)
class StaticExportStep:
    """One build, recording, rendering, or bundling step of an export."""

    kind: StaticExportStepKind
    completed: int | None = None
    total: int | None = None
    elapsed_seconds: float | None = None
    message: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or self.kind not in _STEP_KINDS:
            raise ValueError("static export step kind is invalid")
        for name, value in (("completed", self.completed), ("total", self.total)):
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool) or value < 0
            ):
                raise ValueError(
                    f"static export step {name} must be a nonnegative integer or None"
                )
        if (
            self.completed is not None
            and self.total is not None
            and self.completed > self.total
        ):
            raise ValueError("static export step completed cannot exceed total")
        if self.elapsed_seconds is not None and (
            isinstance(self.elapsed_seconds, bool)
            or not isinstance(self.elapsed_seconds, (int, float))
            or self.elapsed_seconds < 0
            or not math.isfinite(self.elapsed_seconds)
        ):
            raise ValueError(
                "static export step elapsed_seconds must be nonnegative and finite"
            )
        if self.message is not None and not isinstance(self.message, str):
            raise TypeError("static export step message must be a string or None")

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "completed": self.completed,
            "total": self.total,
            "elapsed_seconds": self.elapsed_seconds,
            "message": self.message,
        }


@dataclass(frozen=True, slots=True)
class StaticExportProgress:
    """One export step of a view, or of every view when `view` is None, for
    one static host."""

    view: str | None
    host: StaticHost
    event: StaticExportStep

    def __post_init__(self) -> None:
        if self.view is not None and (not isinstance(self.view, str) or not self.view):
            raise ValueError("static export progress view must be non-empty or None")
        if self.host not in {"snapshot", "browser"}:
            raise ValueError("static export progress host is invalid")
        if not isinstance(self.event, StaticExportStep):
            raise TypeError("static export progress event must be a StaticExportStep")

    @classmethod
    def from_step(
        cls,
        kind: StaticExportStepKind,
        *,
        view: str | None,
        host: StaticHost,
        completed: int | None = None,
        total: int | None = None,
        elapsed_seconds: float | None = None,
        message: str | None = None,
    ) -> StaticExportProgress:
        """Create one export step for a view or every view, and its host."""
        return cls(
            view,
            host,
            StaticExportStep(
                kind,
                completed=completed,
                total=total,
                elapsed_seconds=elapsed_seconds,
                message=message,
            ),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "view": self.view,
            "host": self.host,
            "event": self.event.to_dict(),
        }

    def describe(self) -> str:
        """What the export is doing, for a person who waits."""
        event = self.event
        doing = _DOING[event.kind.split("_")[1 if event.kind[:5] == "state" else 0]]
        if event.completed is None or event.total is None:
            return doing
        return f"{doing}, {event.completed} of {event.total}"


__all__ = [
    "StaticExportProgress",
    "StaticExportStep",
    "StaticExportStepKind",
    "StaticHost",
]
