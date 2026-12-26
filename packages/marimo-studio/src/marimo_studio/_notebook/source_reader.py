"""Read marimo's Python notebook file format with the standard library.

A notebook file is a module that marimo writes and reads back::

    import marimo

    __generated_with = "0.24.0"
    app = marimo.App(width="medium")

    with app.setup:
        import math

    @app.cell(hide_code=True)
    def summary(mo, total):
        mo.md(f"{total}")
        return

    @app.function
    def normalize(value): ...

    if __name__ == "__main__":
        app.run()

``marimo.App(...)`` keywords are the app config. Each ``@app.cell`` function
body is one cell, its function name is the cell name (``_`` for an unnamed
cell), and its decorator keywords are the cell config. ``@app.function`` and
``@app.class_definition`` cells hold one top-level definition, named with a
``*`` prefix as marimo names them.

Definitions and references come from the cell body, as marimo computes them:
the signature and the return tuple are written for linters and omit builtins,
setup names, and definitions no other cell uses. A cell that runs SQL also
references its signature parameters, because marimo writes the tables the
query reads there.
"""

from __future__ import annotations

import ast
import io
import sys
import textwrap
import tokenize
import warnings
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from marimo_studio._notebook.records import CellKind, ListedCell, SourceSpan
from marimo_studio.errors import NotebookSourceError

_CELL_DECORATORS = frozenset({"cell", "function", "class_definition"})
_TOPLEVEL_PREFIX = "*"
_SETUP_NAME = "setup"
_PARSE_FLAGS = ast.PyCF_ONLY_AST | ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
_SQL_CALLS = frozenset({"mo.sql", "marimo.sql", "duckdb.sql", "duckdb.execute"})


@dataclass(frozen=True)
class StaticCell:
    """One cell as its notebook file declares it.

    ``parents`` and ``children`` hold the positions of the cells that define
    a name this cell references, and of the cells that reference a name this
    cell defines.
    """

    code: str
    name: str
    kind: CellKind
    markdown: str | None
    may_display_output: bool
    definitions: tuple[str, ...]
    references: tuple[str, ...]
    parents: tuple[int, ...]
    children: tuple[int, ...]
    column: int | None
    disabled: bool
    hide_code: bool
    source: SourceSpan


@dataclass(frozen=True)
class StaticNotebook:
    cells: tuple[StaticCell, ...]
    app_config: dict[str, object]
    source_revision: str


def read_notebook_source(path: Path, source: str) -> StaticNotebook:
    """Read cells, their graph, and config from a notebook's source.

    Raises ``NotebookSourceError`` with the file and line of the first parse
    error.
    """
    return _Reader(path, source).read()


def read_cells(path: Path, cells: Iterable[ListedCell]) -> StaticNotebook:
    """Read the graph of cells a marimo host lists, each a name, its code, and
    its config. `path` names the notebook in errors."""
    sources = [
        _CellSource(
            kind="setup"
            if name == _SETUP_NAME
            else "function"
            if name.startswith(_TOPLEVEL_PREFIX)
            else "cell",
            name=name,
            code=code,
            options=dict(config),
            span=SourceSpan(start_line=index, end_line=index, end_column=0),
        )
        for index, (name, code, config) in enumerate(cells, start=1)
    ]
    return _Reader(path, "\n".join(cell.code for cell in sources)).link(sources)


@dataclass
class _CellSource:
    kind: CellKind
    name: str
    code: str
    options: dict[str, object]
    span: SourceSpan
    parameters: tuple[str, ...] = ()


class _Reader:
    def __init__(self, path: Path, source: str) -> None:
        self.path = path
        self.source = source
        self.lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    def _error(
        self, message: str, summary: str, hint: str, line: int | None
    ) -> NotebookSourceError:
        return NotebookSourceError(
            f"{self.path}: {message}",
            summary=summary,
            hint=hint,
            path=self.path,
            line=line,
        )

    def _parse_error(self, line: int, message: str) -> NotebookSourceError:
        return self._error(
            f"line {line}: {message}",
            f"{self.path.name} is not a readable Marimo notebook near line {line}.",
            "Fix the notebook so marimo can open it, then save it again.",
            line,
        )

    def read(self) -> StaticNotebook:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                module = compile(self.source, str(self.path), "exec", _PARSE_FLAGS)
        except SyntaxError as error:
            line = error.lineno or 1
            raise self._error(
                f"line {line}: {error.msg}",
                f"{self.path.name} has a syntax error at line {line}.",
                "Fix the syntax error, then save the notebook again.",
                line,
            ) from error
        assert isinstance(module, ast.Module)
        if not module.body:
            raise self._error(
                "the notebook has no marimo cells",
                f"{self.path.name} has no Marimo cells.",
                "Add a cell in Marimo, then save the notebook again.",
                None,
            )
        app_config, cells = self._notebook(module.body)
        return self.link(cells, app_config)

    def link(
        self, cells: list[_CellSource], app_config: dict[str, object] | None = None
    ) -> StaticNotebook:
        return StaticNotebook(
            cells=self._link([self._analyze(cell) for cell in cells]),
            app_config=app_config or {},
            source_revision=sha256(self.source.encode("utf-8")).hexdigest(),
        )

    def _notebook(
        self, body: list[ast.stmt]
    ) -> tuple[dict[str, object], list[_CellSource]]:
        statements = iter(body)
        node = next(statements, None)
        while node is not None and _is_docstring(node):
            node = next(statements, None)
        if not (
            isinstance(node, ast.Import)
            and len(node.names) == 1
            and node.names[0].name == "marimo"
        ):
            raise self._not_a_notebook()
        alias = node.names[0].asname or "marimo"
        node = next(statements, None)
        if _is_generated_with(node):
            node = next(statements, None)
        if node is None or not _is_app(node, alias):
            raise self._not_a_notebook()
        assert isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
        app_config = self._keywords(node.value.keywords)
        cells: list[_CellSource] = []
        for node in statements:
            if _is_run_guard(node):
                break
            cells.append(self._cell(node, first=not cells))
        return app_config, cells

    def _not_a_notebook(self) -> NotebookSourceError:
        return self._error(
            "the file defines no marimo app",
            f"{self.path.name} is not a Marimo notebook.",
            (
                f"Convert it with `marimo convert {self.path.name} -o "
                f"{self.path.stem}_marimo.py`, then open the converted notebook."
            ),
            None,
        )

    def _keywords(self, keywords: list[ast.keyword]) -> dict[str, object]:
        values: dict[str, object] = {}
        for keyword in keywords:
            value = keyword.value
            if keyword.arg is None:
                raise self._parse_error(keyword.lineno, "unexpected keyword unpacking")
            if isinstance(value, ast.Constant):
                values[keyword.arg] = value.value
            elif isinstance(value, ast.List) and all(
                isinstance(item, ast.Constant) for item in value.elts
            ):
                values[keyword.arg] = [
                    item.value for item in value.elts if isinstance(item, ast.Constant)
                ]
            else:
                raise self._parse_error(
                    keyword.lineno, f"keyword {keyword.arg!r} is not a literal"
                )
        return values

    def _cell(self, node: ast.stmt, *, first: bool) -> _CellSource:
        if first and isinstance(node, (ast.With, ast.AsyncWith)) and _is_setup(node):
            return self._setup(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            decorator = _cell_decorator(node)
            if decorator is not None:
                return self._decorated(node, decorator)
        if _is_unparsable(node):
            raise self._error(
                f"line {node.lineno}: the cell is saved as unparsable code",
                f"The notebook cell at line {node.lineno} contains invalid code.",
                "Fix the cell in Marimo, then save the notebook again.",
                node.lineno,
            )
        raise self._parse_error(node.lineno, "expected a cell definition")

    def _setup(self, node: ast.With | ast.AsyncWith) -> _CellSource:
        context = node.items[0].context_expr
        options = (
            self._keywords(context.keywords) if isinstance(context, ast.Call) else {}
        )
        code = self._block(node.lineno + 1, node)
        return _CellSource(
            kind="setup",
            name=_SETUP_NAME,
            code=code.removesuffix("\npass") if code != "pass" else "",
            options=options,
            span=self._span(node.lineno, node),
        )

    def _decorated(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
        decorator: ast.expr,
    ) -> _CellSource:
        options = (
            self._keywords(decorator.keywords)
            if isinstance(decorator, ast.Call)
            else {}
        )
        attribute = _decorator_attribute(decorator)
        start = node.decorator_list[0].lineno
        if attribute == "cell":
            if isinstance(node, ast.ClassDef):
                raise self._parse_error(node.lineno, "@app.cell decorates a class")
            return _CellSource(
                kind="cell",
                name=node.name,
                code=self._cell_body(node),
                options=options,
                span=self._span(start, node),
                parameters=tuple(
                    argument.arg
                    for argument in (
                        *node.args.posonlyargs,
                        *node.args.args,
                        *node.args.kwonlyargs,
                    )
                ),
            )
        # Decorators below the app decorator belong to the definition.
        first_line = (decorator.end_lineno or decorator.lineno) + 1
        code = "\n".join(self.lines[first_line - 1 : node.end_lineno])
        return _CellSource(
            kind="function" if attribute == "function" else "class",
            name=f"{_TOPLEVEL_PREFIX}{node.name}",
            code=_dedent(code),
            options=options,
            span=self._span(start, node),
        )

    def _cell_body(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        header_end, column = _header_end(self.lines, node)
        statements = node.body
        returns = isinstance(statements[-1], ast.Return)
        if header_end == statements[0].lineno:
            # A cell that starts on its signature line, such as
            # `def _(): x = 1; return x`, keeps the text before the return.
            last = statements[-1]
            if returns:
                end = (
                    last.lineno,
                    _character(self.lines[last.lineno - 1], last.col_offset),
                )
            else:
                end = (
                    last.end_lineno or last.lineno,
                    len(self.lines[(last.end_lineno or last.lineno) - 1]),
                )
            text = "\n".join(self.lines[header_end - 1 : end[0]])
            offset = len(text) - len(self.lines[end[0] - 1]) + end[1]
            return text[column:offset].lstrip()
        if returns:
            last_line = statements[-1].lineno - 1
            return _dedent("\n".join(self.lines[header_end:last_line]))
        return self._block(header_end + 1, node)

    def _block(self, first_line: int, node: ast.stmt) -> str:
        """Return the indented block from ``first_line`` through trailing comments."""
        indent = _indentation(self.lines[_node_body(node)[0].lineno - 1])
        end = node.end_lineno or first_line
        while end < len(self.lines) and (
            not self.lines[end].strip() or self.lines[end].startswith(indent)
        ):
            end += 1
        return _dedent("\n".join(self.lines[first_line - 1 : end]))

    def _span(self, start: int, node: ast.stmt) -> SourceSpan:
        end = node.end_lineno or start
        return SourceSpan(
            start_line=start,
            end_line=end,
            end_column=len(self.lines[end - 1]),
        )

    def _analyze(self, cell: _CellSource) -> _AnalyzedCell:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                module = compile(cell.code, str(self.path), "exec", _PARSE_FLAGS)
        except SyntaxError as error:
            line = cell.span.start_line
            raise self._error(
                f"line {line}: {error.msg}",
                f"The notebook cell at line {line} contains invalid code.",
                "Fix the cell in Marimo, then save the notebook again.",
                line,
            ) from error
        assert isinstance(module, ast.Module)
        scope = _CellScope()
        scope.visit_body(module.body)
        defs = frozenset(name for name in scope.module.defs if not _is_private(name))
        refs = frozenset(scope.refs)
        if scope.queries_sql:
            refs |= frozenset(cell.parameters)
        return _AnalyzedCell(
            source=cell,
            defs=defs,
            refs=refs,
            may_display_output=cell.kind not in {"function", "class"}
            and _may_display_output(module, cell.code),
            markdown=_markdown(module, cell.code, defs, refs),
        )

    def _link(self, cells: list[_AnalyzedCell]) -> tuple[StaticCell, ...]:
        owners: dict[str, int] = {}
        for index, cell in enumerate(cells):
            for name in cell.defs:
                if name in owners:
                    raise self._error(
                        f"cells at lines {cells[owners[name]].source.span.start_line} "
                        f"and {cell.source.span.start_line} both define {name!r}",
                        "More than one notebook cell defines the same name.",
                        (
                            "Rename or remove the duplicate definition in Marimo, then "
                            "save the notebook again."
                        ),
                        cell.source.span.start_line,
                    )
                owners[name] = index
        parents = [
            sorted(
                {owners[name] for name in cell.refs if owners.get(name, index) != index}
            )
            for index, cell in enumerate(cells)
        ]
        children: list[list[int]] = [[] for _ in cells]
        for child, cell_parents in enumerate(parents):
            for parent in cell_parents:
                children[parent].append(child)
        cycle = _cycle(parents)
        if cycle is not None:
            line = cells[cycle].source.span.start_line
            raise self._error(
                f"the cell at line {line} depends on itself through other cells",
                "Notebook cells depend on each other in a cycle.",
                (
                    "Remove one reference from the cycle in Marimo, then save the "
                    "notebook again."
                ),
                line,
            )
        return tuple(
            StaticCell(
                code=cell.source.code,
                name=cell.source.name,
                kind=cell.source.kind,
                markdown=cell.markdown,
                may_display_output=cell.may_display_output,
                definitions=tuple(sorted(cell.defs)),
                references=tuple(sorted(cell.refs)),
                parents=tuple(parents[index]),
                children=tuple(children[index]),
                column=_column(cell.source.options.get("column")),
                disabled=cell.source.options.get("disabled") is True,
                hide_code=cell.source.options.get("hide_code") is True,
                source=cell.source.span,
            )
            for index, cell in enumerate(cells)
        )


@dataclass(frozen=True)
class _AnalyzedCell:
    source: _CellSource
    defs: frozenset[str]
    refs: frozenset[str]
    may_display_output: bool
    markdown: str | None


def _cycle(parents: list[list[int]]) -> int | None:
    """Return a cell on a dependency cycle, or ``None`` for an acyclic graph."""
    state = [0] * len(parents)
    for root in range(len(parents)):
        if state[root]:
            continue
        stack: list[tuple[int, Iterator[int]]] = [(root, iter(parents[root]))]
        state[root] = 1
        while stack:
            node, pending = stack[-1]
            parent = next(pending, None)
            if parent is None:
                state[node] = 2
                stack.pop()
            elif state[parent] == 1:
                return parent
            elif state[parent] == 0:
                state[parent] = 1
                stack.append((parent, iter(parents[parent])))
    return None


def _column(value: object) -> int | None:
    return value if type(value) is int else None


def _is_private(name: str) -> bool:
    """Return whether marimo keeps ``name`` local to its cell."""
    return name == "__" or (name.startswith("_") and not name.startswith("__"))


def _is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _is_generated_with(node: ast.stmt | None) -> bool:
    return (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "__generated_with"
        and isinstance(node.value, ast.Constant)
    )


def _is_app(node: ast.stmt, alias: str) -> bool:
    return (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "app"
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == alias
        and node.value.func.attr == "App"
    )


def _is_app_attribute(node: ast.expr, names: frozenset[str]) -> bool:
    if isinstance(node, ast.Call):
        node = node.func
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "app"
        and node.attr in names
    )


def _is_setup(node: ast.With | ast.AsyncWith) -> bool:
    return len(node.items) == 1 and _is_app_attribute(
        node.items[0].context_expr, frozenset({"setup"})
    )


def _cell_decorator(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> ast.expr | None:
    return next(
        (
            decorator
            for decorator in node.decorator_list
            if _is_app_attribute(decorator, _CELL_DECORATORS)
        ),
        None,
    )


def _decorator_attribute(decorator: ast.expr) -> str:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    assert isinstance(target, ast.Attribute)
    return target.attr


def _is_unparsable(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and _is_app_attribute(node.value.func, frozenset({"_unparsable_cell"}))
    )


def _is_run_guard(node: ast.stmt) -> bool:
    return ast.dump(node) == _RUN_GUARD


_RUN_GUARD = ast.dump(ast.parse('if __name__ == "__main__":\n    app.run()').body[0])


def _node_body(node: ast.stmt) -> list[ast.stmt]:
    body = getattr(node, "body", None)
    assert isinstance(body, list) and body
    return body


def _character(line: str, offset: int) -> int:
    """Convert an AST UTF-8 byte offset on ``line`` to a character offset."""
    return len(line.encode("utf-8")[:offset].decode("utf-8", errors="replace"))


def _indentation(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _header_end(
    lines: list[str], node: ast.FunctionDef | ast.AsyncFunctionDef
) -> tuple[int, int]:
    """Return the line and column after the colon that ends a cell signature."""
    segment = "\n".join(lines[node.lineno - 1 : node.body[0].lineno])
    depth = 0
    seen_def = False
    tokens = tokenize.generate_tokens(io.StringIO(segment).readline)
    try:
        for token in tokens:
            if token.type == tokenize.NAME and token.string == "def":
                seen_def = True
            elif token.type == tokenize.OP and token.string in "([{":
                depth += 1
            elif token.type == tokenize.OP and token.string in ")]}":
                depth -= 1
            elif (
                seen_def
                and depth == 0
                and token.type == tokenize.OP
                and token.string == ":"
            ):
                return node.lineno + token.end[0] - 1, token.end[1]
    except tokenize.TokenError:
        pass
    return node.body[0].lineno - 1, 0


def _protected_lines(text: str) -> set[int]:
    """Return the zero-based lines inside multiline string literals."""
    protected: set[int] = set()
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, SyntaxError):
        return protected
    start: int | None = None
    fstring_start = getattr(tokenize, "FSTRING_START", None)
    fstring_end = getattr(tokenize, "FSTRING_END", None)
    for token in tokens:
        if token.type == tokenize.STRING and token.start[0] != token.end[0]:
            protected.update(range(token.start[0], token.end[0]))
        elif fstring_start is not None and token.type == fstring_start:
            start = token.start[0]
        elif (
            fstring_end is not None and token.type == fstring_end and start is not None
        ):
            protected.update(range(start, token.end[0]))
            start = None
    return protected


def _dedent(text: str) -> str:
    """Remove the cell's indentation, leaving under-indented string lines intact."""
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return ""
    protected = _protected_lines("\n".join(lines))
    indent = next(
        (
            _indentation(line)
            for number, line in enumerate(lines)
            if number not in protected and line.strip()
        ),
        "",
    )
    if not indent:
        return textwrap.dedent("\n".join(lines))
    return "\n".join(
        line[len(indent) :]
        if line.startswith(indent)
        else (line if number in protected else line.lstrip(" \t"))
        for number, line in enumerate(lines)
    )


def _may_display_output(module: ast.Module, code: str) -> bool:
    """Return whether a cell ends in a displayed expression or calls a marimo
    output function by name.

    A call inside a function counts even when the cell never calls the
    function. An empty host in a new view is easier to notice than a missing
    result.
    """
    match module.body[-1:]:
        case [ast.Expr(value=ast.Constant(value=None))]:
            pass
        case [ast.Expr()] if not _ends_with_semicolon(code):
            return True
    return any(_writes_output(node) for node in ast.walk(module))


def _writes_output(node: ast.AST) -> bool:
    match node:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id="mo" | "marimo"), attr="sql")
        ):
            return not any(
                keyword.arg == "output"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is False
                for keyword in node.keywords
            )
        case ast.Call(
            func=ast.Attribute(
                value=ast.Attribute(value=ast.Name(id="mo" | "marimo"), attr="output"),
                attr="append" | "replace" | "replace_at_index",
            )
        ):
            return True
    return False


def _ends_with_semicolon(code: str) -> bool:
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(code).readline))
    except (tokenize.TokenError, SyntaxError):
        return code.rstrip().endswith(";")
    ignored = {
        tokenize.NEWLINE,
        tokenize.NL,
        tokenize.COMMENT,
        tokenize.ENDMARKER,
        tokenize.INDENT,
        tokenize.DEDENT,
    }
    significant = [token for token in tokens if token.type not in ignored]
    return bool(significant) and significant[-1].string == ";"


def _markdown(
    module: ast.Module, code: str, defs: frozenset[str], refs: frozenset[str]
) -> str | None:
    """Return the text of a cell that only renders a literal ``mo.md`` call."""
    if refs != {"mo"} or defs:
        return None
    if sum(line.startswith("mo.md(") for line in code.strip().split("\n")) != 1:
        return None
    if len(module.body) != 1 or not isinstance(module.body[0], ast.Expr):
        return None
    call = module.body[0].value
    if not (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "md"
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "mo"
        and len(call.args) == 1
    ):
        return None
    argument = call.args[0]
    if isinstance(argument, ast.JoinedStr):
        if len(argument.values) != 1:
            return None
        argument = argument.values[0]
    if not isinstance(argument, ast.Constant) or not isinstance(argument.value, str):
        return None
    lines = [line.rstrip() for line in argument.value.split("\n")]
    return (
        textwrap.dedent(lines[0]) + "\n" + textwrap.dedent("\n".join(lines[1:]))
    ).strip()


@dataclass
class _Block:
    kind: str
    defs: set[str] = field(default_factory=set)
    global_names: set[str] = field(default_factory=set)


class _CellScope(ast.NodeVisitor):
    """Compute a cell's definitions and references as marimo's compiler does.

    A load is a reference when no visible scope has bound the name yet. A name
    a nested scope reads and the cell binds later at module level is a capture,
    not a reference. Underscore-prefixed names stay private to the cell.
    """

    def __init__(self) -> None:
        self.module = _Block("module")
        self.blocks = [self.module]
        self.refs: set[str] = set()
        self.captures: set[str] = set()
        self.obscured: list[str] = []
        self.queries_sql = False

    def visit_body(self, body: list[ast.stmt]) -> None:
        for statement in body:
            self.visit(statement)
        self.refs |= self.captures - self.module.defs

    def _visible(self) -> Iterator[_Block]:
        current = self.blocks[-1]
        yield current
        for block in reversed(self.blocks[:-1]):
            if block.kind != "class":
                yield block

    def _defined(self, name: str) -> bool:
        return any(name in block.defs for block in self._visible())

    def _define(self, name: str) -> None:
        block = self.blocks[-1]
        if name in block.global_names:
            block = self.module
        block.defs.add(name)

    def _reference(self, name: str) -> None:
        if _is_private(name) or self._defined(name):
            return
        if len(self.blocks) == 1:
            self.refs.add(name)
        else:
            self.captures.add(name)

    def _scoped(self, kind: str, visit: list[ast.AST]) -> _Block:
        block = _Block(kind)
        self.blocks.append(block)
        try:
            for node in visit:
                self.visit(node)
        finally:
            self.blocks.pop()
        return block

    def visit_Call(self, node: ast.Call) -> None:
        # marimo reads the tables these calls query from the SQL text and
        # writes them into the cell's signature.
        function = node.func
        if (
            isinstance(function, ast.Attribute)
            and isinstance(function.value, ast.Name)
            and f"{function.value.id}.{function.attr}" in _SQL_CALLS
        ):
            self.queries_sql = True
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in self.obscured:
            return
        if isinstance(node.ctx, ast.Store):
            self._define(node.id)
        else:
            self._reference(node.id)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        for target in node.targets:
            self.visit(target)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self.visit(node.value)
        self.visit(node.target)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self.visit(node.value)
        self.visit(node.annotation)
        self.visit(node.target)

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        target = next(
            block for block in reversed(self.blocks) if block.kind != "comprehension"
        )
        if target.kind == "function" and node.target.id in target.global_names:
            target = self.module
        target.defs.add(node.target.id)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._define(alias.asname or alias.name.split(".")[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name != "*":
                self._define(alias.asname or alias.name)

    def visit_Global(self, node: ast.Global) -> None:
        for name in node.names:
            self.blocks[-1].global_names.add(name)
            if name not in self.module.defs and not _is_private(name):
                self.captures.add(name)

    def _signature(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
    ) -> None:
        arguments = node.args
        for default in (*arguments.defaults, *arguments.kw_defaults):
            if default is not None:
                self.visit(default)
        if isinstance(node, ast.Lambda):
            return
        # Annotations may name the function itself or a later definition.
        annotations: list[ast.AST] = [
            argument.annotation
            for argument in _arguments(arguments)
            if argument.annotation is not None
        ]
        if node.returns is not None:
            annotations.append(node.returns)
        self._scoped("annotation", annotations)

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for decorator in node.decorator_list:
            self.visit(decorator)
        self._signature(node)
        if self.blocks[-1].kind != "class":
            self._define(node.name)
        block = _Block("function")
        block.defs.update(argument.arg for argument in _arguments(node.args))
        self.blocks.append(block)
        try:
            for statement in node.body:
                self.visit(statement)
        finally:
            self.blocks.pop()
        self._define(node.name)

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._signature(node)
        block = _Block("function")
        block.defs.update(argument.arg for argument in _arguments(node.args))
        self.blocks.append(block)
        try:
            self.visit(node.body)
        finally:
            self.blocks.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        for keyword in node.keywords:
            self.visit(keyword)
        self._scoped("class", list(node.body))
        self._define(node.name)

    def _comprehension(
        self, node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp
    ) -> None:
        first, *rest = node.generators
        visit: list[ast.AST] = [first.target, *first.ifs, *rest]
        # The first iterable reads a class namespace it is nested in.
        if any(block.kind == "class" for block in self._visible()):
            self.visit(first.iter)
        else:
            visit.insert(0, first.iter)
        visit.extend(
            (node.value, node.key) if isinstance(node, ast.DictComp) else (node.elt,)
        )
        self._scoped("comprehension", visit)

    visit_ListComp = _comprehension
    visit_SetComp = _comprehension
    visit_GeneratorExp = _comprehension
    visit_DictComp = _comprehension

    def visit_comprehension(self, node: ast.comprehension) -> None:
        self.visit(node.iter)
        self.visit(node.target)
        for condition in node.ifs:
            self.visit(condition)

    def _try(
        self,
        body: list[ast.stmt],
        handlers: list[ast.ExceptHandler],
        rest: list[ast.stmt],
    ) -> None:
        for statement in body:
            self.visit(statement)
        for handler in handlers:
            if handler.type is not None:
                self.visit(handler.type)
            if handler.name is not None:
                self.obscured.append(handler.name)
            try:
                for statement in handler.body:
                    self.visit(statement)
            finally:
                if handler.name is not None:
                    self.obscured.pop()
        for statement in rest:
            self.visit(statement)

    def visit_Try(self, node: ast.Try) -> None:
        self._try(node.body, node.handlers, [*node.orelse, *node.finalbody])

    if sys.version_info >= (3, 11):

        def visit_TryStar(self, node: ast.TryStar) -> None:
            self._try(node.body, node.handlers, [*node.orelse, *node.finalbody])

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.pattern is not None:
            self.visit(node.pattern)
        if node.name is not None:
            self._define(node.name)

    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name is not None:
            self._define(node.name)

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        for key in node.keys:
            self.visit(key)
        for pattern in node.patterns:
            self.visit(pattern)
        if node.rest is not None:
            self._define(node.rest)


def _arguments(arguments: ast.arguments) -> Iterator[ast.arg]:
    yield from arguments.posonlyargs
    yield from arguments.args
    if arguments.vararg is not None:
        yield arguments.vararg
    yield from arguments.kwonlyargs
    if arguments.kwarg is not None:
        yield arguments.kwarg
