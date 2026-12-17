"""The values a client reads by name, and how a view's `view.toml` declares them.

A read names a value. `Values` resolves the name to the marimo-export
`ReadSpec` that answers it, and carries the rules every read of the client
applies. A view declares values in `view.toml`:

```toml
rules = ["rules.py"]

[values.order-counts]
variable = "orders"
pointer = "/rows"
transform = "transforms.py:count_by_region"
accept = ["application/json"]
```

`transform` names a function of a Python file in the view's directory as
`FILE:FUNCTION`, or is one Python expression that evaluates to a callable.
`rules` lists Python files whose `register(rules)` adds data and media rules.

A page's hosts also declare values, one per target and accept list, under the
name `host_name` gives it. A `mo-value` host reads `summary.total` as data
under that name, which reads `summary` at the pointer `/total`. An output
host reads it under `summary.total@display`, or `summary.total@image/png` for
its `accept` list. `@` cannot appear in a `[values.NAME]` name or end a
selector, so a host's name never collides with a declared one.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from types import MappingProxyType

from marimo_export import ReadSpec, Rules, Transform
from marimo_export.values import ValueSelector, normalize_accept

DATA_ACCEPT = ("application/vnd.apache.arrow.stream", "application/json")
"""What a `mo-value` host reads a value in, in order: Arrow for a table,
JSON otherwise."""

DISPLAY_ACCEPT = ("*/*",)
"""What an output host without `accept` reads: the runtime's rendering."""

_DISPLAY = "display"
_VALUE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,127}")
_TRANSFORM_FILE = re.compile(r"(?P<path>[^\s:]+\.py):(?P<call>[A-Za-z_][A-Za-z0-9_]*)")
_ENTRY_KEYS = ("variable", "pointer", "transform", "accept")
MAX_VALUES = 256
MAX_SOURCE_BYTES = 1024 * 1024


def is_value_name(text: str) -> bool:
    """Whether `text` can name a `[values.NAME]` entry: a letter or `_`, then
    letters, digits, `_`, and `-`, at most 128 characters."""
    return _VALUE_NAME.fullmatch(text) is not None


def selector_read(selector: str, accept: Iterable[str] = ()) -> ReadSpec:
    """The read a selector such as `report.rows[0]["total"]` names: its root
    variable at the RFC 6901 pointer of its steps.

    Raises `SelectorError`, a `ValueError`, for text that is not a selector.
    """
    parsed = ValueSelector(selector)
    tokens = (
        str(key).replace("~", "~0").replace("/", "~1") for _kind, key in parsed.path
    )
    return ReadSpec(
        parsed.root, "".join(f"/{token}" for token in tokens), accept=tuple(accept)
    )


def host_name(target: str, accept: tuple[str, ...]) -> str:
    """The name a page host that reads `target` in `accept` reads it under.

    A data host, which reads `DATA_ACCEPT`, reads `target` itself. Any other
    host reads `target@display` for `DISPLAY_ACCEPT`, or `target@` and its
    accept list joined by commas, such as `chart@image/svg+xml,image/png`.
    """
    if accept == DATA_ACCEPT:
        return target
    suffix = _DISPLAY if accept == DISPLAY_ACCEPT else ",".join(accept)
    return f"{target}@{suffix}"


def host_target(name: str) -> tuple[str, tuple[str, ...]]:
    """The target and accept list of a name `host_name` gave, the inverse of
    `host_name`. A name without a host suffix is a data host's."""
    target, at, suffix = name.rpartition("@")
    if not at or not target or "]" in suffix or '"' in suffix:
        return name, DATA_ACCEPT
    if suffix == _DISPLAY:
        return target, DISPLAY_ACCEPT
    try:
        accept = normalize_accept(suffix.split(","))
    except (TypeError, ValueError):
        return name, DATA_ACCEPT
    if accept in {(), DISPLAY_ACCEPT, DATA_ACCEPT}:
        return name, DATA_ACCEPT
    return target, accept


@dataclass(frozen=True)
class Declared:
    """One value a client may read by name.

    `read` selects the value, transforms it, and asks for its media types.
    A request that names no media types reads in `read.accept`, and an
    export records that answer. With `fixed_accept`, a request may ask only
    for those types.
    """

    read: ReadSpec
    fixed_accept: bool = False


def shared_types(declared: Declared, accept: tuple[str, ...]) -> tuple[str, ...]:
    """The types a host that reads `accept` reads `declared` in: `accept`
    itself, or for a declaration that lists `accept`, each type both lists
    hold, in the host's order. Entries match by equality, so `*/*`, the
    runtime's display form, matches only `*/*`. Empty when the two lists
    share none."""
    if not declared.fixed_accept:
        return accept
    return tuple(item for item in accept if item in declared.read.accept)


def in_types(declared: Declared, accept: tuple[str, ...]) -> Declared:
    """`declared` as a host that reads `accept` reads it, in `shared_types`.
    A declaration that shares no type with the host keeps its own list, so
    a read of it answers `not-acceptable`."""
    shared = shared_types(declared, accept)
    if not shared:
        return declared
    return replace(declared, read=replace(declared.read, accept=shared))


@dataclass(frozen=True)
class Values:
    """The values a client reads by name, and the rules its reads apply.

    `declared` maps each declared name to its read. With `any_selector`, a
    name that is a selector and no declared name reads what the selector
    names, as for a host whose selector the page picks at runtime. `roots`
    allows the selectors of those variables alone, ahead of a declared value
    a host's name would alias, so the controls an export sets read their own
    variables whatever the view declares.
    """

    declared: Mapping[str, Declared] = field(default_factory=dict)
    rules: tuple[Rules, ...] = ()
    any_selector: bool = False
    roots: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "declared", MappingProxyType(dict(self.declared)))

    def __hash__(self) -> int:
        entries = tuple(sorted(self.declared.items(), key=lambda item: item[0]))
        return hash((entries, self.rules, self.any_selector, self.roots))

    @property
    def variables(self) -> dict[str, str]:
        """The variable each declared value reads, by value name."""
        return {name: entry.read.variable for name, entry in self.declared.items()}

    def resolve(self, name: str) -> Declared | None:
        """The read `name` names for this client, or None when the client may
        not read it.

        A name `declared` holds reads its value. A host's name of a selector
        of a variable in `roots` reads that selector. A host's name of a
        declared value, such as `order-counts@display`, reads that value in
        the host's types, as `in_types` gives them.
        """
        declared = self.declared.get(name)
        if declared is not None:
            return declared
        target, accept = host_target(name)
        try:
            read: ReadSpec | None = selector_read(target, accept)
        except ValueError:
            read = None
        if read is not None and read.variable in self.roots:
            return Declared(read)
        base = self.declared.get(target)
        if base is not None:
            return in_types(base, accept)
        if read is not None and self.any_selector:
            return Declared(read)
        return None

    def reading(self, roots: Iterable[str]) -> Values:
        """These values, and also every selector of the variables `roots`."""
        return replace(self, roots=self.roots | frozenset(roots))


VALUES_INVALID = "view-values-invalid"
"""The diagnostic code of `view.toml` values or rules a read cannot use."""

VALUE_UNDECLARED = "value-undeclared"
"""The diagnostic code of a host or render that names a value `view.toml`
does not declare and that is not a selector."""


VALUE_NOT_ACCEPTABLE = "value-not-acceptable"
"""The diagnostic code of a page host that reads a declared value in types
its declaration's `accept` leaves out."""


NO_VALUES = Values()
"""Values for a client that reads no value by name."""


class DeclarationError(ValueError):
    """`view.toml` declares values a read cannot use. The message names the
    entry and how to fix it."""


def declaration_scopes(
    document: Mapping[str, object],
) -> dict[str | None, Mapping[str, object]]:
    """Group a view manifest's declarations by notebook source.

    ``None`` refers to the implicit notebook. Manifest decoding checks the
    shape of the source tables.
    """
    sources = document.get("sources")
    if not isinstance(sources, dict):
        return {None: document}
    return {
        alias: table
        for alias, table in sources.items()
        if isinstance(alias, str) and isinstance(table, dict)
    }


def declared_files(document: Mapping[str, object]) -> tuple[PurePosixPath, ...]:
    """The files in the view's directory that `document`'s `rules` and value
    transforms name, for a build to snapshot. Entries that name no file are
    left out, and `load_declarations` reports them."""
    names: list[str] = []
    for declaration in declaration_scopes(document).values():
        rules = declaration.get("rules")
        if isinstance(rules, list):
            names.extend(item for item in rules if isinstance(item, str))
        values = declaration.get("values")
        if isinstance(values, dict):
            for entry in values.values():
                transform = entry.get("transform") if isinstance(entry, dict) else None
                found = (
                    _TRANSFORM_FILE.fullmatch(transform)
                    if isinstance(transform, str)
                    else None
                )
                if found is not None:
                    names.append(found["path"])
    paths: dict[PurePosixPath, None] = {}
    for name in names:
        try:
            paths[_relative(name, "")] = None
        except DeclarationError:
            continue
    return tuple(paths)


def load_declarations(root: Path, document: Mapping[str, object]) -> Values:
    """The values and rules `document`, a parsed `view.toml`, declares, with
    the sources of their files read from the view directory `root`.

    Raises `DeclarationError` for an unknown key, a name or variable outside
    the grammar, a malformed pointer or accept list, a transform or rules
    file that is missing or does not define what the entry names, and a
    transform expression that is not one Python expression.
    """
    rules = document.get("rules", [])
    if not isinstance(rules, list) or not all(isinstance(item, str) for item in rules):
        raise DeclarationError(
            "rules must be a list of Python files in the view's directory, "
            'such as rules = ["rules.py"]'
        )
    loaded_rules = tuple(_rules(root, item) for item in rules)
    values = document.get("values", {})
    if not isinstance(values, dict):
        raise DeclarationError(
            "values must be a table of named values, such as [values.totals]"
        )
    if len(values) > MAX_VALUES:
        raise DeclarationError(f"values declares more than {MAX_VALUES} values")
    declared = {name: _declared(root, name, entry) for name, entry in values.items()}
    return Values(declared, loaded_rules)


def _declared(root: Path, name: str, entry: object) -> Declared:
    where = f"values.{name}"
    if not is_value_name(name):
        raise DeclarationError(
            f"{where}: a value name starts with a letter or _ and holds letters, "
            "digits, _, and -, at most 128 characters"
        )
    if not isinstance(entry, dict):
        raise DeclarationError(f"{where} must be a table with a variable")
    unknown = sorted(set(entry) - set(_ENTRY_KEYS))
    if unknown:
        raise DeclarationError(
            f"{where} sets {unknown[0]!r}. A value sets {', '.join(_ENTRY_KEYS)}"
        )
    variable = entry.get("variable")
    if (
        not isinstance(variable, str)
        or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable) is None
    ):
        raise DeclarationError(
            f"{where}.variable must name a notebook variable, such as variable = "
            '"orders"'
        )
    pointer = entry.get("pointer", "")
    if not isinstance(pointer, str):
        raise DeclarationError(f"{where}.pointer must be a JSON Pointer string")
    fixed = "accept" in entry
    accept = entry.get("accept", [])
    if not isinstance(accept, list) or not all(
        isinstance(item, str) for item in accept
    ):
        raise DeclarationError(f"{where}.accept must be a list of media types")
    if fixed and not accept:
        raise DeclarationError(
            f'{where}.accept must list at least one media type. "*/*" asks for '
            "the runtime's own rendering"
        )
    transform = entry.get("transform")
    if transform is not None and not isinstance(transform, str):
        raise DeclarationError(
            f'{where}.transform must be "FILE.py:FUNCTION" or one Python expression'
        )
    try:
        read = ReadSpec(
            variable,
            pointer,
            None if transform is None else _transform(root, where, transform),
            tuple(accept),
        )
    except (TypeError, ValueError) as error:
        if isinstance(error, DeclarationError):
            raise
        raise DeclarationError(f"{where}: {error}") from None
    return Declared(read, fixed)


def _transform(root: Path, where: str, text: str) -> Transform:
    found = _TRANSFORM_FILE.fullmatch(text)
    if found is None:
        try:
            compile(text.strip(), f"{where}.transform", "eval")
        except SyntaxError as error:
            raise DeclarationError(
                f'{where}.transform is neither "FILE.py:FUNCTION" nor one Python '
                f"expression: {error.msg}"
            ) from None
        return Transform(text.strip(), filename=f"view.toml {where}.transform")
    path = _relative(found["path"], f"{where}.transform")
    source = _source(root, path, f"{where}.transform")
    call = found["call"]
    if call not in _top_level_names(source, path):
        raise DeclarationError(
            f"{where}.transform names {call}, which {path} does not define"
        )
    return Transform(source, call, filename=path.as_posix())


def _rules(root: Path, text: str) -> Rules:
    path = _relative(text, "rules")
    source = _source(root, path, "rules")
    if "register" not in _top_level_names(source, path):
        raise DeclarationError(f"rules lists {path}, which defines no register(rules)")
    return Rules(source, filename=path.as_posix())


def _relative(text: str, where: str) -> PurePosixPath:
    path = PurePosixPath(text)
    prefix = f"{where}: " if where else ""
    if (
        not text
        or "\\" in text
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in text.split("/"))
        or path.suffix != ".py"
    ):
        raise DeclarationError(
            f"{prefix}{text!r} must be a .py file in the view's directory"
        )
    return path


def _source(root: Path, path: PurePosixPath, where: str) -> str:
    file = root.joinpath(*path.parts)
    if file.is_symlink() or not file.is_file():
        raise DeclarationError(f"{where} names {path}, which the view does not hold")
    if file.stat().st_size > MAX_SOURCE_BYTES:
        raise DeclarationError(
            f"{where} names {path}, which exceeds {MAX_SOURCE_BYTES:,} bytes"
        )
    try:
        return file.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise DeclarationError(f"{path} is not UTF-8 text") from None


def _top_level_names(source: str, path: PurePosixPath) -> set[str]:
    try:
        module = ast.parse(source, path.as_posix())
    except SyntaxError as error:
        raise DeclarationError(
            f"{path} has a syntax error on line {error.lineno}: {error.msg}"
        ) from None
    names: set[str] = set()
    for node in module.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(
                target.id for target in node.targets if isinstance(target, ast.Name)
            )
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names
