"""The configuration a `browser` host runs a view's notebook from.

A notebook whose `[tool.marimo-studio]` sets `host = "browser"` runs in the
reader's browser, in Pyodide. Its page loads `BrowserConfiguration`, which
names the Pyodide distribution, the marimo wheel the page's worker installs,
the notebook's source, and the view's grant. The browser build writes the
wheel below `WHEELS` in the asset directory, with `marimo.json` naming it and
the Pyodide distribution it runs on.

The source keeps the notebook's PEP 723 `dependencies`, which the worker
installs, as marimo's WASM export does. Studio's own requirement and its
configuration tables leave it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from importlib.metadata import packages_distributions
from pathlib import Path, PurePosixPath

import msgspec
from marimo_export import Rules
from packaging.utils import canonicalize_name

from marimo_studio._host.grant import Grant
from marimo_studio._host.values import Declared
from marimo_studio._protocol import browser as model
from marimo_studio._workspace.metadata import browser_notebook_metadata_source
from marimo_studio.errors import BrowserConfigurationTooLargeError, ProtocolError

WHEELS = PurePosixPath("wheels")
"""The directory below the browser assets that holds the marimo wheel."""

MAX_BYTES = 16 * 1024 * 1024
"""The most bytes an encoded configuration may hold."""


class _Built(msgspec.Struct, frozen=True):
    version: str
    wheel: str
    pyodide: str


@dataclass(frozen=True)
class BrowserWheel:
    """The marimo wheel the browser build wrote, at `path` below the asset
    directory, and the Pyodide distribution it runs on."""

    path: PurePosixPath
    pyodide: str

    @classmethod
    def read(cls, assets: Path) -> BrowserWheel:
        """Read `wheels/marimo.json` below `assets`. Raises `ProtocolError`
        when the build wrote no wheel."""
        path = assets / WHEELS / "marimo.json"
        try:
            built = msgspec.json.decode(path.read_bytes(), type=_Built)
        except (OSError, msgspec.DecodeError, msgspec.ValidationError) as error:
            raise ProtocolError(
                f"The browser build has no marimo wheel at {path}. Run `pnpm build`."
            ) from error
        wheel = WHEELS / built.wheel
        if len(wheel.parts) != 2 or not (assets / wheel).is_file():
            raise ProtocolError(f"{path} names no wheel beside it. Run `pnpm build`.")
        return cls(wheel, built.pyodide)


def _imported_distributions(source: str) -> frozenset[str]:
    """The distributions whose modules the notebook imports, so a provider
    dependency the notebook also uses stays in its metadata."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return frozenset()
    modules = {
        alias.name.partition(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    modules.update(
        node.module.partition(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module
    )
    distributions = packages_distributions()
    imported = {canonicalize_name(module) for module in modules}
    imported.update(
        canonicalize_name(distribution)
        for module in modules
        for distribution in distributions.get(module, ())
    )
    return frozenset(imported)


def notebook_source(path: Path) -> str:
    """The notebook's source as the browser runs it."""
    source = path.read_text(encoding="utf-8")
    return browser_notebook_metadata_source(
        path, source, imported_distributions=_imported_distributions(source)
    )


def _source(source: Rules) -> model.BrowserSource:
    return model.BrowserSource(
        filename=source.filename, language=source.language, source=source.source
    )


def _value(entry: Declared) -> model.BrowserValue:
    read = entry.read
    transform = read.transform
    return model.BrowserValue(
        accept=read.accept,
        fixed_accept=entry.fixed_accept,
        pointer=read.pointer,
        transform=None
        if transform is None
        else model.BrowserTransform(
            call=transform.call,
            filename=transform.filename,
            language=transform.language,
            source=transform.source,
        ),
        variable=read.variable,
    )


def configuration(
    view: str,
    revision: str,
    grant: Grant,
    notebook: Path,
    marimo: BrowserWheel,
    wheel: str,
) -> bytes:
    """The encoded configuration of view `view` at `revision`, whose page
    reaches the marimo wheel at the URL `wheel`, relative to the
    configuration.

    Raises `BrowserConfigurationTooLargeError` above `MAX_BYTES`.
    """
    encoded = msgspec.json.encode(
        model.BrowserConfiguration(
            version=1,
            view=model.ViewName(view),
            revision=model.ViewRevision(revision),
            pyodide=marimo.pyodide,
            wheel=wheel,
            notebook=model.BrowserNotebook(
                filename=notebook.name, source=notebook_source(notebook)
            ),
            grant=model.BrowserGrant(
                operations=tuple(sorted(grant.operations)),
                values={
                    name: _value(entry)
                    for name, entry in sorted(grant.values.declared.items())
                },
                rules=tuple(_source(source) for source in grant.values.rules),
                any_value=grant.values.any_selector,
            ),
        )
    )
    if len(encoded) > MAX_BYTES:
        raise BrowserConfigurationTooLargeError(len(encoded), MAX_BYTES)
    return encoded
