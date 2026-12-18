"""`states.yaml`: the recording plan a view's export follows.

A view project may hold `states.yaml` beside `view.toml`. It is a
marimo-export recording plan:

```yaml
default_state: default
states:
  default: {}
  overview: { threshold: 0.5 }
matrix:
  threshold: [0.25, 0.5, 0.75]
  region: [[North], [South]]
```

`states` and `matrix` name notebook variables bound to controls and give
them the values the control's frontend sends. A control a state leaves out
keeps the notebook's own value, so the empty state `default` records the
notebook as it is. `limits` and `widgets` apply as the plan reference
describes. Studio records the values and the cell outputs the view's hosts
show, and cell source when the view's grant holds `code`, so a view's plan
names no `reads`, `outputs`, or `include_code`.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

import yaml
from marimo_export import RecordingPlan
from marimo_export.errors import SpecError

from marimo_studio._providers.host._shapes import STATES_PATH
from marimo_studio.errors import ViewProjectError
from marimo_studio.view_providers import ProjectDiagnostic, SourceLocation


class PlanError(ViewProjectError):
    """`states.yaml` is not a recording plan a view's export can follow."""

    code = "prepared-states-invalid"

    def __init__(
        self, message: str, line: int = 1, *, path: PurePosixPath = STATES_PATH
    ) -> None:
        self.location = SourceLocation(path, line, 1)
        super().__init__(
            f"{path}: {message}",
            source=path.as_posix(),
            line=line,
            column=1,
            hint=f"Fix {path} as the marimo-export recording plan reference "
            "describes, then build the view again.",
        )
        self.summary = message

    @property
    def diagnostic(self) -> ProjectDiagnostic:
        return ProjectDiagnostic(
            self.code, "error", self.summary, self.public_hint, self.location
        )


_VIEW_OWNED = {
    "ordinary": "Replace ordinary overrides with marimo controls in the notebook, "
    "then name those controls in states or matrix.",
    "reads": "a view's plan names no reads: Studio records the values its hosts show",
    "rules": "a view's plan names no rules: list them in view.toml as "
    'rules = ["rules.py"], which the page\'s reads and its recording share',
    "outputs": "a view's plan names no outputs: Studio records the cells its "
    "hosts show",
    "include_code": 'a view\'s plan names no include_code: add "code" to '
    "capabilities in view.toml, which the page's streams and its recording "
    "share",
}
"""The plan keys a view project decides elsewhere, and what to do instead."""


def load_plan(root: Path, *, source: str | None = None) -> RecordingPlan | None:
    """Read a view's `states.yaml` or a site's `states.<source>.yaml`.
    A missing plan selects the notebook defaults. Raises `PlanError` for a
    symlink, an invalid plan, or entries outside the view's recording
    contract. A key the view decides
    elsewhere fails before the plan resolves any file it names."""
    name = STATES_PATH if source is None else PurePosixPath(f"states.{source}.yaml")
    if name.parent != PurePosixPath("."):
        raise PlanError("Expected a notebook source name")
    path = root / name
    if path.is_symlink():
        raise PlanError("Expected a regular file, found a symlink", path=name)
    if not path.exists():
        return None
    _refuse_view_owned(path)
    try:
        plan = RecordingPlan.from_file(path)
    except SpecError as error:
        raise PlanError(str(error).replace(str(path), name.name), path=name) from None
    return plan


def _refuse_view_owned(path: Path) -> None:
    """Raise `PlanError` at the first top-level key of `path` that the view
    decides elsewhere. A document that does not parse is left for
    `RecordingPlan.from_file` to report."""
    try:
        document = yaml.compose(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return
    if not isinstance(document, yaml.MappingNode):
        return
    for key, _value in document.value:
        message = _VIEW_OWNED.get(key.value) if isinstance(key.value, str) else None
        if message is not None:
            raise PlanError(
                message, key.start_mark.line + 1, path=PurePosixPath(path.name)
            )
