# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "datamodel-code-generator==0.72.0",
#   "ruff==0.16.4",
# ]
# ///
"""Generate marimo_studio._protocol from Studio's OpenAPI documents.

Run it through `pnpm protocol:generate`. `--check` fails when the committed files
are stale, which `pnpm lint` runs.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from datamodel_code_generator import (  # pyright: ignore[reportMissingImports]
    DataModelType,
    DatetimeClassType,
    InputFileType,
    PythonVersion,
    generate,
)

ROOT = Path(__file__).resolve().parents[3]
DESTINATION = (
    ROOT / "packages" / "marimo-studio" / "src" / "marimo_studio" / "_protocol"
)
DOCUMENTS = ROOT / "packages" / "protocol" / "scripts"
COMMAND = "pnpm protocol:generate"
HEADER = (
    "# Copyright 2026 Marimo. All rights reserved.\n"
    "# Generated from packages/protocol.\n"
    "# Do not edit. Regenerate with `pnpm protocol:generate`.\n"
)
METHODS = ("get", "post", "put", "patch", "delete")


# msgspec decodes tuple fields from JSON arrays without changing the wire format.
class TupleArrays(ast.NodeTransformer):
    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node.value, ast.Name) and node.value.id == "list":
            node.value.id = "tuple"
            node.slice = ast.Tuple(elts=[node.slice, ast.Constant(value=Ellipsis)])
        return node


def sorted_keys(value: Any) -> Any:
    """Keep model and field ordering independent of the document's layout."""
    if isinstance(value, dict):
        return {key: sorted_keys(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [sorted_keys(item) for item in value]
    return value


def tuple_arrays(source: bytes) -> bytes:
    """Rewrite array annotations using the AST's UTF-8 byte offsets."""
    lines = source.splitlines(keepends=True)
    # Rewrite annotations only, preserving the generated header and layout.
    for node in sorted(
        (
            node
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.AnnAssign)
        ),
        key=lambda node: (node.lineno, node.col_offset),
        reverse=True,
    ):
        annotation = node.annotation
        if not any(
            isinstance(child, ast.Subscript)
            and isinstance(child.value, ast.Name)
            and child.value.id == "list"
            for child in ast.walk(annotation)
        ):
            continue
        assert annotation.end_lineno is not None
        assert annotation.end_col_offset is not None
        start = sum(map(len, lines[: annotation.lineno - 1])) + annotation.col_offset
        end = (
            sum(map(len, lines[: annotation.end_lineno - 1]))
            + annotation.end_col_offset
        )
        replacement = ast.unparse(TupleArrays().visit(annotation)).encode("utf-8")
        source = source[:start] + replacement + source[end:]
    return source


def format_generated(output_path: Path) -> None:
    subprocess.run(
        [
            "ruff",
            "format",
            "--isolated",
            "--line-length",
            "79",
            str(output_path),
        ],
        check=True,
    )


def generate_models(document: dict[str, Any], output_path: Path) -> None:
    # Freeze records and keep identifier types distinct, with the same wire shape.
    schemas = document["components"]["schemas"]
    template_data = defaultdict(dict)
    for name, schema in schemas.items():
        template_data[name]["base_class_kwargs"] = {"frozen": "True"}
        if schema.get("additionalProperties") is False:
            template_data[name]["base_class_kwargs"]["forbid_unknown_fields"] = "True"
        if schema.keys().isdisjoint({"enum", "format"}) and (
            schema.get("type") == "string"
        ):
            template_data[name]["newtype"] = True

    generate(
        input_=document,
        input_file_type=InputFileType.OpenAPI,
        output=output_path,
        output_model_type=DataModelType.MsgspecStruct,
        target_python_version=PythonVersion.PY_310,
        disable_timestamp=True,
        use_union_operator=True,
        use_standard_collections=True,
        use_standard_primitive_types=True,
        output_datetime_class=DatetimeClassType.Datetime,
        enum_field_as_literal="all",
        strict_nullable=True,
        field_constraints=True,
        apply_default_values_for_required_fields=True,
        use_annotated=True,
        custom_template_dir=Path(__file__).parent / "templates",
        extra_template_data=template_data,
        additional_imports=["typing.TYPE_CHECKING", "typing.NewType"],
        formatters=["builtin"],
        custom_file_header=(
            HEADER + "# ruff: noqa: TC003 - msgspec resolves annotations at runtime\n"
            "# ruff: noqa: RUF036 - the generator orders unions, not the wire shape"
        ),
    )

    output_path.write_bytes(tuple_arrays(output_path.read_bytes()))

    format_generated(output_path)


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


def openapi(script: str, *flags: str) -> dict[str, Any]:
    """The OpenAPI document that `script` in packages/protocol prints, with
    model and field order independent of its layout."""
    printed = subprocess.run(
        ["node", str(DOCUMENTS / script), *flags], check=True, capture_output=True
    )
    document: dict[str, Any] = sorted_keys(json.loads(printed.stdout))
    return document


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    document = openapi("openapi.ts", "--experimental")
    workspace = openapi("workspace-openapi.ts")
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory)
        generate_models(document, output / "protocol.py")
        generate_models(workspace, output / "workspace.py")
        generate_models(openapi("browser-openapi.ts"), output / "browser.py")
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
        for name in ("routes.py", "workspace_routes.py"):
            format_generated(output / name)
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
