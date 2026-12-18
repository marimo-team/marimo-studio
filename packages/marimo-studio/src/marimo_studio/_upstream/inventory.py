from __future__ import annotations

from collections import defaultdict
from html.parser import HTMLParser

import msgspec

from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import UpstreamHost


class _CellAnalysis(msgspec.Struct):
    defs: tuple[str, ...]


class _Analysis(msgspec.Struct):
    notebook_id: protocol.NotebookId
    document_etag: protocol.Etag
    cells: dict[protocol.CellId, _CellAnalysis]


class _AnalysisMessage(msgspec.Struct):
    analysis: _Analysis


def _preview(value: str | None) -> str:
    text = " ".join((value or "")[:161].split())
    text = "".join(char for char in text if char.isprintable())
    return text if len(value or "") <= 160 else text[:159] + "…"


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.label = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        self.label = (
            self.label or attributes.get("aria-label") or attributes.get("alt") or ""
        )

    def handle_data(self, data: str) -> None:
        if self.lasttag not in {"script", "style"}:
            self.parts.append(data)


def _output(media: protocol.Media | None) -> str:
    if media is None:
        return ""
    if media.mimetype in {"text/html", "text/markdown", "image/svg+xml"}:
        parser = _Text()
        parser.feed(media.data[:8192])
        return _preview(parser.label or " ".join(parser.parts)) or media.mimetype
    if media.mimetype.startswith("text/") or media.mimetype == "application/json":
        return _preview(media.data)
    return media.mimetype


def _recency(execution: protocol.Execution) -> tuple[bool, float]:
    """Order a cell's executions: pending ones first, then by creation."""
    created = execution.created_at
    return (
        not isinstance(execution.state, protocol.ExecutionCompleted),
        float("-inf") if created is None else created.timestamp(),
    )


async def inventory(
    host: UpstreamHost, notebook_id: protocol.NotebookId
) -> list[dict[str, str]]:
    snapshot = await host.notebook(notebook_id)
    cells = {m.cell.id: m.cell for m in snapshot.messages("cell", protocol.CellMessage)}
    documents = snapshot.messages("document", protocol.DocumentMessage)
    analyses = snapshot.messages("analysis", _AnalysisMessage)
    definitions: dict[protocol.CellId, _CellAnalysis] = {}
    if (
        documents
        and analyses
        and analyses[-1].analysis.notebook_id == notebook_id
        and analyses[-1].analysis.document_etag == documents[-1].document.etag
    ):
        definitions = analyses[-1].analysis.cells
    every_execution = {
        m.execution.id: m.execution
        for m in snapshot.messages("execution", protocol.ExecutionMessage)
    }
    executions: dict[protocol.CellId, protocol.Execution] = {}
    for execution in every_execution.values():
        cell_id = execution.cell_id
        if cell_id is None or cell_id not in cells:
            continue
        latest = executions.get(cell_id)
        if latest is None or _recency(execution) > _recency(latest):
            executions[cell_id] = execution

    def defines(variable: protocol.Variable) -> bool:
        execution = every_execution.get(variable.execution_id)
        cell = (
            definitions.get(execution.cell_id)
            if execution and execution.cell_id
            else None
        )
        return cell is not None and variable.name in cell.defs

    # A retained scratch execution or another cell can bind a name too. The
    # cell that currently defines it owns the name.
    variables: dict[str, protocol.Variable] = {}
    for message in snapshot.messages("variable", protocol.VariableMessage):
        variable = message.variable
        bound = variables.get(variable.name)
        if bound is None or (defines(variable) and not defines(bound)):
            variables[variable.name] = variable
    statuses: dict[protocol.ExecutionId, str] = {}
    consumers: dict[protocol.ExecutionId, list[protocol.ExecutionId]] = defaultdict(
        list
    )
    stale: list[protocol.ExecutionId] = []
    for cell in cells.values():
        execution = executions.get(cell.id)
        if execution is None:
            continue
        state = execution.state
        if execution.code_fingerprint != cell.code_fingerprint:
            stale.append(execution.id)
        if not isinstance(state, protocol.ExecutionCompleted):
            statuses[execution.id] = "running"
            continue
        if isinstance(state.outcome, protocol.SucceededOutcome):
            statuses[execution.id] = "ready"
        elif isinstance(state.outcome, protocol.CancelledOutcome):
            statuses[execution.id] = "unrun"
        else:
            statuses[execution.id] = "error"
        for name, revision in state.depends_on.items():
            variable = variables.get(name)
            if (variable.revision if variable else None) != revision:
                stale.append(execution.id)
            elif variable is not None:
                consumers[variable.execution_id].append(execution.id)
    while stale:
        producer = stale.pop()
        statuses[producer] = "stale"
        stale.extend(consumers.pop(producer, ()))

    outputs = {
        m.output.execution_id: m.output.media
        for m in snapshot.messages("output", protocol.OutputMessage)
    }
    rows: list[dict[str, str]] = []
    names = {
        name: {
            "kind": "variable",
            "name": name,
            "status": statuses.get(var.execution_id, "unknown"),
            "preview": _preview(var.preview),
        }
        for name, var in variables.items()
    }
    for cell in cells.values():
        execution = executions.get(cell.id)
        status = statuses[execution.id] if execution else "unrun"
        if cell.id in definitions:
            for name in definitions[cell.id].defs:
                names.setdefault(
                    name,
                    {
                        "kind": "variable",
                        "name": name,
                        "status": "unknown" if status == "ready" else status,
                        "preview": "",
                    },
                )
        if cell.name != "_":
            media = outputs.get(execution.id) if execution else None
            rows.append(
                {
                    "kind": "cell",
                    "name": cell.name,
                    "status": status,
                    "preview": _output(media),
                }
            )
    return sorted(
        [*names.values(), *rows],
        key=lambda item: (item["kind"] == "cell", item["name"].casefold()),
    )
