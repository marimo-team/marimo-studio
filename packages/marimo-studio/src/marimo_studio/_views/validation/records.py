"""Return one validation shape across static and runtime evidence."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal, TypeAlias, cast

ValidationStage: TypeAlias = Literal["validation", "static", "runtime"]


@dataclass(frozen=True)
class ValidationIssue:
    """One problem and repair step reported by validation."""

    stage: ValidationStage
    severity: Literal["warning", "error"]
    code: str
    message: str
    advice: str
    view: str | None = None
    target: str | None = None
    source: dict[str, object] | None = None
    notebook: str | None = None
    """The name of the notebook the problem is in, or None for the default."""

    def to_dict(self) -> dict[str, object]:
        value: dict[str, object] = {
            "stage": self.stage,
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "advice": self.advice,
        }
        if self.notebook is not None:
            value["notebook"] = self.notebook
        if self.view is not None:
            value["view"] = self.view
        if self.target is not None:
            value["target"] = self.target
        if self.source is not None:
            value["source"] = self.source
        return value


CheckStatus: TypeAlias = Literal["pass", "warn", "fail"]


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    message: str
    code: str | None = None
    details: dict[str, Any] | None = None
    notebook: str | None = None

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        if self.notebook is None:
            value.pop("notebook")
        if self.code is None:
            value.pop("code")
        if self.details is None:
            value.pop("details")
        return value


def _check_issue(
    stage: ValidationStage,
    result: CheckResult,
    *,
    default_view: str | None,
) -> ValidationIssue:
    """Preserve one failed check's repair context."""
    details = result.details or {}
    view = details.get("view")
    if not isinstance(view, str):
        views = details.get("views")
        view = views[0] if isinstance(views, list) and views else None
    target = details.get("target")
    source = details.get("source")
    hint = details.get("hint")
    return ValidationIssue(
        stage=stage,
        severity="error" if result.status == "fail" else "warning",
        code=result.code or result.name,
        message=result.message,
        advice=(
            hint
            if isinstance(hint, str) and hint
            else _default_check_advice(stage, result)
        ),
        view=view if isinstance(view, str) else default_view,
        target=target if isinstance(target, str) else None,
        source=_string_keyed_mapping(source),
        notebook=result.notebook,
    )


def _check_issues(
    checks: tuple[CheckResult, ...],
    stage: ValidationStage,
    *,
    default_view: str | None,
) -> tuple[ValidationIssue, ...]:
    """Return issues for every failed or warning check."""
    return tuple(
        _check_issue(stage, result, default_view=default_view)
        for result in checks
        if result.status != "pass"
    )


def _string_keyed_mapping(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        return None
    return cast(dict[str, object], value)


def _default_check_advice(stage: str, result: CheckResult) -> str:
    if result.name == "runtime-assets":
        return "Rebuild the Studio browser assets, then rerun validation."
    if stage == "static":
        return "Fix the referenced notebook or view source, then rerun validation."
    if result.name == "runtime":
        return "Fix what the message names, then check again."
    return "Fix the projected notebook output, then rerun validation."


@dataclass(frozen=True)
class CheckReport:
    """Static checks for a Studio workspace."""

    path: Path
    notebook: Path | None
    view: str | None
    checks: tuple[CheckResult, ...]

    @property
    def ok(self) -> bool:
        return not any(result.status == "fail" for result in self.checks)

    def extend(self, checks: tuple[CheckResult, ...]) -> CheckReport:
        return replace(self, checks=(*self.checks, *checks))

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "ok": self.ok,
            "notebook": None if self.notebook is None else str(self.notebook),
            "view": self.view,
            "checks": [result.to_dict() for result in self.checks],
        }


ValidationLevel = Literal["static", "runtime"]


@dataclass(frozen=True)
class ValidationReport:
    """Stable agent and CLI validation result.

    ``evidence`` holds the checks of each stage that ran: ``static``, and
    ``runtime`` at the runtime level.
    """

    path: Path
    notebook: Path | None
    view: str | None
    level: ValidationLevel
    ok: bool
    issues: tuple[ValidationIssue, ...]
    evidence: Mapping[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 1,
            "notebook": None if self.notebook is None else str(self.notebook),
            "view": self.view,
            "level": self.level,
            "ok": self.ok,
            "issues": [issue.to_dict() for issue in self.issues],
            "evidence": dict(self.evidence),
        }

    @classmethod
    def from_checks(
        cls,
        static: CheckReport,
        *,
        level: ValidationLevel = "static",
        runtime: tuple[CheckResult, ...] = (),
    ) -> ValidationReport:
        evidence: dict[str, object] = {
            "static": {"checks": [item.to_dict() for item in static.checks]}
        }
        issues = _check_issues(static.checks, "static", default_view=static.view)
        if level == "runtime":
            evidence["runtime"] = {"checks": [item.to_dict() for item in runtime]}
            issues = (
                *issues,
                *_check_issues(runtime, "runtime", default_view=static.view),
            )
        return cls(
            path=static.path,
            notebook=static.notebook,
            view=static.view,
            level=level,
            ok=not any(issue.severity == "error" for issue in issues),
            issues=issues,
            evidence=evidence,
        )
