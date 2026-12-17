"""Generate marimo_studio._protocol from Studio's OpenAPI document.

Run through `pnpm protocol:generate`, or `node scripts/protocol.ts check` to
fail when the committed files are stale. `scripts/protocol.ts` runs this script
with the interpreter of the environment that marimo's locked
`protocols/host/generate.py` declares, and this script drives that generator
from the pinned checkout.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
CHECKOUT = ROOT / ".cache" / "marimo"
DESTINATION = (
    ROOT / "packages" / "marimo-studio" / "src" / "marimo_studio" / "_protocol"
)
COMMAND = "pnpm protocol:generate"
HEADER = (
    "# Copyright 2026 Marimo. All rights reserved.\n"
    "# Generated from packages/protocol by marimo's protocols/host/generate.py.\n"
    "# Do not edit. Regenerate with `pnpm protocol:generate`.\n"
)
METHODS = ("get", "post", "put", "patch", "delete")
WORKSPACE_OPENAPI = ROOT / "packages" / "protocol" / "scripts" / "workspace-openapi.ts"
BROWSER_OPENAPI = ROOT / "packages" / "protocol" / "scripts" / "browser-openapi.ts"


def load_generator() -> Any:
    """Import marimo's generator, reading Studio's document instead of marimo's."""
    revision = json.loads((ROOT / "package.json").read_text())["marimo"]["revision"]
    head = (CHECKOUT / ".git" / "HEAD").read_text().strip()
    if head != revision:
        raise SystemExit(
            f"{CHECKOUT} is at {head}, not {revision}. Run `pnpm bootstrap`."
        )
    path = CHECKOUT / "protocols" / "host" / "generate.py"
    spec = importlib.util.spec_from_file_location("generate", path)
    assert spec is not None and spec.loader is not None
    generate: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generate)
    # The generator runs `ruff` from the environment it was locked with.
    os.environ["PATH"] = os.pathsep.join(
        (str(Path(sys.executable).parent), os.environ.get("PATH", ""))
    )
    generate.OPENAPI = ROOT / "packages" / "protocol" / "scripts" / "openapi.ts"
    generate.COMMAND = COMMAND
    return generate


def studio_header(source: str) -> str:
    """Replace the header marimo's generator writes with Studio's."""
    marimo = (
        "# Copyright 2026 Marimo. All rights reserved.\n"
        "# AUTO-GENERATED FILE — DO NOT EDIT.\n"
        "# Generated from packages/host-protocol.\n"
        f"# Regenerate with `{COMMAND}`.\n"
    )
    if not source.startswith(marimo):
        raise SystemExit("marimo's generator wrote an unexpected header.")
    return HEADER + source.removeprefix(marimo)


def _route_table(document: dict[str, Any]) -> str:
    rows = sorted(
        (
            (operation.get("operationId"), method.upper(), path)
            for path, item in document["paths"].items()
            for method, operation in item.items()
            if method in METHODS
        ),
        key=lambda row: (row[2], row[1]),
    )
    return ast.unparse(
        ast.Tuple(
            elts=[
                ast.Call(
                    func=ast.Name(id="Route"),
                    args=[ast.Constant(value=value) for value in row],
                    keywords=[],
                )
                for row in rows
            ]
        )
    )


def routes(document: dict[str, Any]) -> str:
    """Write the route table as Python source, one row per OpenAPI operation."""
    return (
        HEADER
        + '"""Every route of the Studio API, with the operation that names it.\n\n'
        + "`operation` is the route's OpenAPI `operationId`, or None for a route\n"
        + 'that no operation names.\n"""\n\n'
        + "from __future__ import annotations\n\n"
        + "from typing import Literal\n\n"
        + "from msgspec import Struct\n\n\n"
        + "class Route(Struct, frozen=True):\n"
        + "    operation: str | None\n"
        + '    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]\n'
        + "    path: str\n\n\n"
        + f"ROUTES: tuple[Route, ...] = {_route_table(document)}\n"
    )


def workspace_routes(document: dict[str, Any]) -> str:
    """Write the workspace API's route table, paths below its base."""
    return (
        HEADER
        + '"""Every route of the workspace API, with the operation that names it.\n\n'
        + 'Paths are below `/api` on the Studio origin.\n"""\n\n'
        + "from __future__ import annotations\n\n"
        + "from marimo_studio._protocol.routes import Route\n\n"
        + f"WORKSPACE_ROUTES: tuple[Route, ...] = {_route_table(document)}\n"
    )


def printed_openapi(script: Path) -> dict[str, Any]:
    """Ask packages/protocol for the OpenAPI document `script` prints."""
    printed = subprocess.run(["node", str(script)], check=True, capture_output=True)
    document: dict[str, Any] = json.loads(printed.stdout)
    return document


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    generate = load_generator()
    document = generate.sorted_keys(generate.openapi(experimental=True))
    workspace = generate.sorted_keys(printed_openapi(WORKSPACE_OPENAPI))
    browser = generate.sorted_keys(printed_openapi(BROWSER_OPENAPI))
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory)
        generate.generate_models(document, output / "protocol.py")
        generate.generate_models(workspace, output / "workspace.py")
        generate.generate_models(browser, output / "browser.py")
        (output / "protocol_events.py").write_text(
            generate.event_adapters(document, relative_import=True),
            encoding="utf-8",
        )
        (output / "routes.py").write_text(routes(document), encoding="utf-8")
        (output / "workspace_routes.py").write_text(
            workspace_routes(workspace), encoding="utf-8"
        )
        (output / "__init__.py").write_text(
            HEADER
            + '"""Studio\'s host protocol, workspace API, and browser host\n'
            + 'configuration models and routes."""\n',
            encoding="utf-8",
        )
        for name in (
            "protocol.py",
            "protocol_events.py",
            "workspace.py",
            "browser.py",
        ):
            path = output / name
            path.write_text(studio_header(path.read_text("utf-8")), "utf-8")
        for name in ("protocol_events.py", "routes.py", "workspace_routes.py"):
            generate.format_generated(output / name)
        stale = False
        for generated in sorted(output.iterdir()):
            target = DESTINATION / generated.name
            content = generated.read_bytes()
            if target.exists() and target.read_bytes() == content:
                continue
            stale = True
            if not args.check:
                DESTINATION.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
        known = {path.name for path in output.iterdir()}
        extra = sorted(
            path.name
            for path in DESTINATION.glob("*")
            if path.name not in known and path.name != "__pycache__"
        )
        if extra:
            stale = True
            if not args.check:
                for name in extra:
                    (DESTINATION / name).unlink()
    if stale and args.check:
        sys.exit(f"Studio's protocol models are stale. Run `{COMMAND}`.")
    print("Studio's protocol models are current.")


if __name__ == "__main__":
    main()
