"""Protect the compact provider extension boundary."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any, cast

import pytest

from marimo_studio._artifacts.inputs import project_input_paths
from marimo_studio._filesystem.budgets import FileBudget
from marimo_studio._filesystem.paths import validate_relative_path
from marimo_studio._providers.host import _shapes as shapes_module
from marimo_studio._providers.host import conformance as conformance_module
from marimo_studio._providers.host import starters as starters_module
from marimo_studio._providers.host.registry import (
    ProviderRegistry,
)
from marimo_studio._views.project_inspection import inspection_request
from marimo_studio.errors import ConfigurationError
from marimo_studio.view_providers import (
    BuildInput,
    BuildResult,
    ProjectDiagnostic,
    ProjectionSite,
    ProviderAvailability,
    ProviderError,
    ProviderInfo,
    ProviderStarter,
    Render,
    RenderCell,
    Snippets,
    SourceDocument,
    SourceLocation,
    ViewProject,
)
from marimo_studio.view_providers._targets import MAX_VALUE_TARGETS

from ..provider_test_support import (
    ProviderStub,
    candidate,
    inspection,
    provider_build_request,
    provider_starter_context,
)

pytestmark = pytest.mark.supported_python


@pytest.mark.parametrize(
    "path",
    (
        "",
        "../outside",
        "/absolute",
        "C:/windows",
        "folder//file",
        "folder\\file",
        "folder/\u0000file",
        "cafe\u0301.txt",
        "nested/CON.txt",
        "LPT9/style.css",
        "COM¹.txt",
        "LPT²/data.json",
        "CONIN$",
        "CONOUT$.txt",
        "trailing.",
        "question?.js",
        "a" * 256,
    ),
)
def test_provider_paths_reject_noncanonical_project_locations(path: str) -> None:
    with pytest.raises(ValueError):
        validate_relative_path(path, field="test path")


@pytest.mark.parametrize(
    ("snippets", "problem"),
    (
        (Snippets(variable="#value()"), r"requires \$name in its variable snippet"),
        (Snippets(cell="#cell(name)"), r"requires \$name in its cell snippet"),
        (("$name", "$name"), "requires snippets to be a Snippets record"),
    ),
)
def test_provider_snippets_name_the_result(snippets: object, problem: str) -> None:
    info = ProviderInfo("Reports", "Builds report frontends.")
    object.__setattr__(info, "snippets", snippets)

    with pytest.raises(ConfigurationError, match=problem):
        conformance_module.ProviderConformance.validate_info(
            info, provider="acme/report"
        )


def test_provider_info_contains_only_discovery_contracts() -> None:
    info = ProviderInfo(
        title="Reports",
        summary="Builds report frontends.",
        options=frozenset({"template", "entrypoint"}),
    )

    assert info.to_dict() == {
        "schema": 1,
        "title": "Reports",
        "summary": "Builds report frontends.",
        "options": ["entrypoint", "template"],
        "requirement": None,
        "snippets": {
            "variable": '<span mo-value="$name"></span>',
            "cell": '<marimo-cell name="$name"></marimo-cell>',
        },
    }


@pytest.mark.parametrize(
    "reported",
    (
        ProviderAvailability(False),
        ProviderAvailability(False, reason="The executable is missing."),
        ProviderAvailability(False, action="Install the provider executable."),
    ),
    ids=("bare", "reason", "action"),
)
def test_unavailable_provider_records_have_actionable_recovery(
    reported: ProviderAvailability,
) -> None:
    provider = ProviderStub("example/html", "html")
    cast(Any, provider).availability = lambda: reported
    installed = ProviderRegistry((candidate("html", provider),)).get("test-html/html")

    availability = installed.availability()

    assert availability.reason
    assert availability.action
    if reported.reason is not None:
        assert availability.reason == reported.reason
    if reported.action is not None:
        assert availability.action == reported.action


def test_build_inputs_exclude_undeclared_dependency_directories(
    tmp_path: Path,
) -> None:
    root = tmp_path / "view"
    source = root / "src" / "App.tsx"
    dependency = root / "node_modules" / "package" / "index.js"
    source.parent.mkdir(parents=True)
    dependency.parent.mkdir(parents=True)
    source.write_text("export default 1;\n", encoding="utf-8")
    dependency.write_text("generated dependency\n", encoding="utf-8")
    manifest = root / "view.toml"
    manifest.write_text("schema = 2\n", encoding="utf-8")
    project = ViewProject("dashboard", root, manifest, "example/report", {})
    selected = replace(
        inspection(),
        documents=(SourceDocument(PurePosixPath("src/App.tsx"), "tsx", "edit"),),
        inputs=(
            BuildInput(PurePosixPath("src"), "directory"),
            BuildInput(PurePosixPath("view.toml"), "file"),
        ),
    )

    assert project_input_paths(project, selected) == (
        PurePosixPath("src/App.tsx"),
        PurePosixPath("view.toml"),
    )


@pytest.mark.parametrize(
    "files",
    (
        {PurePosixPath("VIEW.TOML"): b"owned by core"},
        {PurePosixPath(".artifacts/file"): b"generated"},
        {
            PurePosixPath("App.tsx"): b"one",
            PurePosixPath("app.tsx"): b"two",
        },
        {
            PurePosixPath("src"): b"file",
            PurePosixPath("src/app.tsx"): b"child",
        },
    ),
)
def test_starter_files_cannot_claim_core_or_ambiguous_paths(
    files: dict[PurePosixPath, bytes],
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    provider.plan = files
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])

    with pytest.raises(ConfigurationError, match=r"reserves|colliding|overlapping"):
        installed.create(
            provider.starter,
            provider_starter_context(tmp_path),
        )


def test_starters_cannot_declare_overlapping_documents() -> None:
    starter = ProviderStarter(
        "default",
        "Page",
        "A page.",
        (PurePosixPath("src"), PurePosixPath("src/index.html")),
    )

    with pytest.raises(ConfigurationError, match="overlapping"):
        starters_module.validate_starters("example/html", (starter,))


def test_starters_declare_capabilities_from_the_view_vocabulary() -> None:
    starter = ProviderStarter(
        "default",
        "Page",
        "A page.",
        (PurePosixPath("index.html"),),
        capabilities=cast(Any, ("run", "teleport")),
    )

    with pytest.raises(ConfigurationError, match="teleport"):
        starters_module.validate_starters("example/html", (starter,))


def test_starter_plan_uses_targets_from_its_notebook_context(
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    context = provider_starter_context(tmp_path)
    target = next(iter(context.cell_targets.values()))
    provider.plan_cell_targets = (replace(target, target="another-cell"),)
    registry = ProviderRegistry((candidate("html", provider),))

    with pytest.raises(ConfigurationError, match="undeclared cell target"):
        registry.get(registry.ids[0]).create(provider.starter, context)


def test_starter_context_limits_aggregate_graph_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = ProviderStub("example/html", "html")
    context = provider_starter_context(tmp_path)
    registry = ProviderRegistry((candidate("html", provider),))
    monkeypatch.setattr(starters_module, "_MAX_STARTER_METADATA_RECORDS", 0)

    with pytest.raises(ConfigurationError, match="graph and symbol metadata"):
        registry.get(registry.ids[0]).create(provider.starter, context)


def test_starter_context_limits_encoded_size_before_transport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = ProviderStub("example/html", "html")
    context = provider_starter_context(tmp_path)
    registry = ProviderRegistry((candidate("html", provider),))
    monkeypatch.setattr(starters_module, "_MAX_STARTER_CONTEXT_BYTES", 1)

    with pytest.raises(ConfigurationError, match="encoded starter notebook context"):
        registry.get(registry.ids[0]).create(provider.starter, context)


def test_provider_cannot_expose_the_core_manifest_in_the_editor(
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    provider.inspection = replace(
        inspection(),
        documents=(SourceDocument(PurePosixPath("VIEW.TOML"), "toml", "edit"),),
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    with pytest.raises(
        ConfigurationError, match=r"cannot expose Studio-owned 'view[.]toml'"
    ):
        installed.inspect(inspection_request(project))


def test_provider_inspection_cache_stays_outside_the_view_project(
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    root = tmp_path / "view"
    root.mkdir()
    project = ViewProject(
        "dashboard",
        root,
        root / "view.toml",
        installed.key,
        {},
    )

    with pytest.raises(ConfigurationError, match=r"cache outside the view project"):
        installed.inspect(
            replace(
                inspection_request(project),
                cache_root=root / ".artifacts" / ".cache",
            )
        )


def test_source_documents_can_stay_outside_build_inputs(tmp_path: Path) -> None:
    provider = ProviderStub("example/html", "html")
    provider.inspection = replace(
        inspection(),
        documents=(
            SourceDocument(PurePosixPath("index.html"), "html", "edit"),
            SourceDocument(PurePosixPath("AGENTS.md"), "markdown", "edit"),
        ),
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    root = tmp_path / "view"
    root.mkdir()
    project = ViewProject(
        "dashboard",
        root,
        root / "view.toml",
        installed.key,
        {},
    )
    project.manifest.write_text("schema = 2\n", encoding="utf-8")
    project.root.joinpath("index.html").write_text("<main></main>", encoding="utf-8")
    project.root.joinpath("AGENTS.md").write_text(
        "# Provider instructions\n", encoding="utf-8"
    )

    accepted = installed.inspect(inspection_request(project))

    assert [document.path for document in accepted.documents] == [
        PurePosixPath("index.html"),
        PurePosixPath("AGENTS.md"),
    ]
    assert project_input_paths(project, accepted) == (
        PurePosixPath("index.html"),
        PurePosixPath("view.toml"),
    )


def test_provider_diagnostics_locate_manifest_and_input_errors(
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    root = tmp_path / "view"
    root.mkdir()
    project = ViewProject(
        "dashboard",
        root,
        root / "view.toml",
        installed.key,
        {},
    )
    project.manifest.write_text("schema = 2\n", encoding="utf-8")
    project.root.joinpath("index.html").write_text("<main></main>", encoding="utf-8")
    manifest_diagnostic = ProjectDiagnostic(
        "provider-option-invalid",
        "error",
        "The provider option is invalid.",
        source=SourceLocation(PurePosixPath("view.toml"), 1, 1),
    )
    provider.inspection = replace(
        inspection(),
        diagnostics=(manifest_diagnostic,),
    )

    accepted = installed.inspect(inspection_request(project))
    assert [document.path for document in accepted.documents] == [
        PurePosixPath("index.html"),
    ]
    staging = tmp_path / "staging"
    staging.mkdir()
    staging.joinpath("index.html").write_text("<main></main>", encoding="utf-8")
    provider.report = BuildResult(PurePosixPath("index.html"), (manifest_diagnostic,))
    assert installed.build(
        provider_build_request(
            project,
            accepted,
            staging,
            cache_root=tmp_path / "cache",
        )
    ).diagnostics == (manifest_diagnostic,)

    provider.inspection = replace(
        inspection(),
        diagnostics=(
            replace(
                manifest_diagnostic,
                source=SourceLocation(PurePosixPath("private.toml"), 1, 1),
            ),
        ),
    )
    inspected = installed.inspect(inspection_request(project))
    (diagnostic,) = inspected.diagnostics
    assert diagnostic.source is None
    assert diagnostic.message == "private.toml:1:1: The provider option is invalid."
    provider.report = BuildResult(None, provider.inspection.diagnostics)
    result = installed.build(
        provider_build_request(
            project,
            inspected,
            staging,
            cache_root=tmp_path / "cache",
        )
    )
    assert result.diagnostics == (diagnostic,)


def test_inspection_errors_open_their_python_source_with_python_language(
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    provider.inspection_error = ProviderError(
        "loader.py has no load().",
        source=SourceLocation(PurePosixPath("loader.py"), 3, 1),
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    tmp_path.joinpath("loader.py").write_text("import json\n", encoding="utf-8")
    project = ViewProject(
        "dashboard", tmp_path, tmp_path / "view.toml", installed.key, {}
    )

    inspected = installed.inspect(inspection_request(project))

    assert SourceDocument(PurePosixPath("loader.py"), "python", "edit") in (
        inspected.documents
    )


def test_studio_adds_its_files_and_guidance_to_every_inspection(
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    tmp_path.joinpath("AGENTS.md").write_text("# Agents\n", encoding="utf-8")
    project = ViewProject(
        "dashboard", tmp_path, tmp_path / "view.toml", installed.key, {}
    )

    inspection = installed.inspect(inspection_request(project))

    assert [item.path.as_posix() for item in inspection.documents] == [
        "index.html",
        "AGENTS.md",
    ]
    assert [item.path.as_posix() for item in inspection.inputs] == [
        "index.html",
        "view.toml",
        "states.yaml",
    ]


@pytest.mark.parametrize(
    ("kind", "target"),
    (
        ("cell", "report.total"),
        ("cell", "_"),
        ("value", "report..total"),
        ("value", "report.__dict__"),
        ("output", f"items[{1 << 53}]"),
        ("value", chr(0xD800)),
        ("value", "report" + ".item" * 65),
    ),
)
def test_provider_site_targets_use_the_runtime_selector_grammar(
    tmp_path: Path,
    kind: str,
    target: str,
) -> None:
    provider = ProviderStub("example/html", "html")
    provider.inspection = replace(
        inspection(),
        sites=(
            ProjectionSite(
                cast(Any, kind),
                (target,),
                SourceLocation(PurePosixPath("index.html"), 1, 1),
                0,
            ),
        ),
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    inspected = installed.inspect(inspection_request(project))
    assert inspected.sites == ()
    (diagnostic,) = inspected.diagnostics
    assert diagnostic.code == "projection-target-invalid"
    assert diagnostic.source == SourceLocation(PurePosixPath("index.html"), 1, 1)


@pytest.mark.parametrize(
    ("targets", "message"),
    (
        ((), "non-empty tuple"),
        (("summary", "summary"), "unique"),
        (
            tuple(f"value_{index}" for index in range(MAX_VALUE_TARGETS + 1)),
            "target limit",
        ),
    ),
)
def test_provider_site_target_lists_are_provider_contracts(
    tmp_path: Path,
    targets: tuple[str, ...],
    message: str,
) -> None:
    provider = ProviderStub("example/html", "html")
    provider.inspection = replace(
        inspection(),
        sites=(
            ProjectionSite(
                "value",
                targets,
                SourceLocation(PurePosixPath("index.html"), 1, 1),
                0,
            ),
        ),
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    with pytest.raises(ConfigurationError, match=message):
        installed.inspect(inspection_request(project))


def test_provider_site_accepts_nested_value_targets(tmp_path: Path) -> None:
    provider = ProviderStub("example/html", "html")
    target = 'report.rows[0]["market.value"].total'
    provider.inspection = replace(
        inspection(),
        sites=(
            ProjectionSite(
                "value",
                (target,),
                SourceLocation(PurePosixPath("index.html"), 1, 1),
                0,
            ),
        ),
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    assert installed.inspect(inspection_request(project)).sites[0].targets == (target,)


def test_provider_site_accepts_native_cell_names_and_configured_aliases(
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    targets = ("_summary", "résumé", "report-name")
    provider.inspection = replace(
        inspection(),
        sites=(
            ProjectionSite(
                "cell",
                targets,
                SourceLocation(PurePosixPath("index.html"), 1, 1),
                0,
            ),
        ),
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    assert installed.inspect(inspection_request(project)).sites[0].targets == (targets)


@pytest.mark.parametrize(
    "inputs",
    (
        (
            BuildInput(PurePosixPath("index.html"), "file"),
            BuildInput(PurePosixPath("view.toml"), "file"),
            BuildInput(PurePosixPath("VIEW.TOML"), "file"),
        ),
        (
            BuildInput(PurePosixPath("index.html"), "file"),
            BuildInput(PurePosixPath("view.toml"), "file"),
            BuildInput(PurePosixPath("SRC"), "directory"),
            BuildInput(PurePosixPath("src/App.tsx"), "file"),
        ),
        (
            BuildInput(PurePosixPath("index.html"), "file"),
            BuildInput(PurePosixPath("VIEW.TOML"), "file"),
        ),
    ),
)
def test_provider_build_inputs_are_cross_platform_unambiguous(
    tmp_path: Path,
    inputs: tuple[BuildInput, ...],
) -> None:
    provider = ProviderStub("example/html", "html")
    provider.inspection = replace(inspection(), inputs=inputs)
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    with pytest.raises(ConfigurationError, match=r"case-colliding|overlapping"):
        installed.inspect(inspection_request(project))


@pytest.mark.parametrize("case", ("editor-case-collision", "unsafe-coordinate"))
def test_provider_inspection_rejects_cross_runtime_records(
    tmp_path: Path,
    case: str,
) -> None:
    provider = ProviderStub("example/html", "html")
    if case == "editor-case-collision":
        provider.inspection = replace(
            inspection(),
            documents=(
                SourceDocument(PurePosixPath("src/App.tsx"), "tsx", "edit"),
                SourceDocument(PurePosixPath("src/app.tsx"), "tsx", "edit"),
            ),
            inputs=(
                BuildInput(PurePosixPath("src"), "directory"),
                BuildInput(PurePosixPath("view.toml"), "file"),
            ),
        )
    else:
        provider.inspection = replace(
            inspection(),
            sites=(
                ProjectionSite(
                    "cell",
                    ("overview",),
                    SourceLocation(PurePosixPath("index.html"), 1 << 53, 1),
                    0,
                ),
            ),
        )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    with pytest.raises(ConfigurationError, match=r"case-colliding|browser-safe"):
        installed.inspect(inspection_request(project))


@pytest.mark.parametrize(
    "field",
    ("documents", "inputs", "sites", "diagnostics"),
)
def test_provider_inspection_collections_are_bounded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
) -> None:
    provider = ProviderStub("example/html", "html")
    selected = inspection()
    limit = {
        "documents": "MAX_DOCUMENTS",
        "inputs": "_MAX_BUILD_INPUTS",
        "sites": "_MAX_SITES",
        "diagnostics": "_MAX_DIAGNOSTICS",
    }[field]
    monkeypatch.setattr(conformance_module, limit, 1)
    if field == "documents":
        selected = replace(
            selected,
            documents=tuple(
                SourceDocument(PurePosixPath(f"source-{index}.html"), "html", "edit")
                for index in range(2)
            ),
        )
    elif field == "inputs":
        selected = replace(
            selected,
            inputs=tuple(
                BuildInput(PurePosixPath(f"source-{index}.html"), "file")
                for index in range(2)
            ),
        )
    elif field == "sites":
        selected = replace(
            selected,
            sites=tuple(
                ProjectionSite(
                    "value",
                    ("report",),
                    SourceLocation(PurePosixPath("index.html"), 1, 1),
                    index,
                )
                for index in range(2)
            ),
        )
    else:
        selected = replace(
            selected,
            diagnostics=tuple(
                ProjectDiagnostic(
                    "provider-error",
                    "error",
                    "Invalid provider record.",
                )
                for _index in range(2)
            ),
        )
    provider.inspection = selected
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    with pytest.raises(ConfigurationError, match="limits"):
        installed.inspect(inspection_request(project))


@pytest.mark.parametrize(
    "case",
    ("entries", "depth", "text", "nodes"),
)
def test_provider_options_are_bounded(
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    provider = ProviderStub("example/html", "html")
    registry = ProviderRegistry((candidate("html", provider),))
    limit, options = {
        "entries": ("_MAX_OPTIONS", {"first": 1, "second": 2}),
        "depth": ("_MAX_JSON_DEPTH", {"nested": [[0]]}),
        "text": ("MAX_PROVIDER_TEXT_BYTES", {"text": "xx"}),
        "nodes": ("_MAX_JSON_NODES", {"items": [0]}),
    }[case]
    key = registry.ids[0]
    owner = conformance_module if limit == "_MAX_OPTIONS" else shapes_module
    monkeypatch.setattr(owner, limit, 1)

    with pytest.raises(ConfigurationError, match=r"limits|bounded|entries"):
        registry.validate_project(
            ViewProject(
                "dashboard",
                Path("view"),
                Path("view/view.toml"),
                key,
                cast(Any, options),
            )
        )


def test_provider_options_share_one_encoded_byte_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = ProviderStub("example/html", "html")
    registry = ProviderRegistry((candidate("html", provider),))
    key = registry.ids[0]
    monkeypatch.setattr(shapes_module, "_MAX_JSON_BYTES", 20)

    with pytest.raises(ConfigurationError, match="encoded bytes"):
        registry.validate_project(
            ViewProject(
                "dashboard",
                Path("view"),
                Path("view/view.toml"),
                key,
                {"first": "aa", "second": "bb"},
            )
        )


def test_provider_sites_share_one_encoded_byte_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = ProviderStub("example/html", "html")
    provider.inspection = replace(
        inspection(),
        sites=tuple(
            ProjectionSite(
                "value",
                ("report",),
                SourceLocation(PurePosixPath("index.html"), 1, 1),
                index,
            )
            for index in range(2)
        ),
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])
    monkeypatch.setattr(conformance_module, "_MAX_SITE_BYTES", 150)
    project = ViewProject(
        "dashboard",
        tmp_path,
        tmp_path / "view.toml",
        installed.key,
        {},
    )

    with pytest.raises(ConfigurationError, match=r"projection sites.*encoded bytes"):
        installed.inspect(inspection_request(project))


@pytest.mark.parametrize(
    ("budget", "files", "message"),
    (
        (
            FileBudget(1, 10, 10),
            {
                PurePosixPath("index.html"): b"a",
                PurePosixPath("app.js"): b"b",
            },
            "contains 2 files",
        ),
        (
            FileBudget(10, 1, 10),
            {PurePosixPath("index.html"): b"ab"},
            "per-file limit",
        ),
        (
            FileBudget(10, 10, 2),
            {
                PurePosixPath("index.html"): b"ab",
                PurePosixPath("app.js"): b"c",
            },
            "more than 2 bytes",
        ),
    ),
)
def test_provider_starter_files_respect_the_project_input_budget(
    monkeypatch: pytest.MonkeyPatch,
    budget: FileBudget,
    files: dict[PurePosixPath, bytes],
    message: str,
    tmp_path: Path,
) -> None:
    provider = ProviderStub("example/html", "html")
    provider.plan = files
    monkeypatch.setattr(starters_module, "BUILD_INPUT_BUDGET", budget)
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])

    with pytest.raises(ConfigurationError, match=message):
        installed.create(provider.starter, provider_starter_context(tmp_path))


def test_a_render_can_read_as_many_cells_as_cell_hosts(tmp_path: Path) -> None:
    provider = ProviderStub("example/html", "html")
    reads = tuple(
        RenderCell(
            f"cell_{index}",
            SourceLocation(PurePosixPath("index.html"), 1, 1),
            ("image/png",),
        )
        for index in range(200)
    )
    provider.inspection = replace(
        inspection(), renders=(Render(PurePosixPath("index.html"), cells=reads),)
    )
    registry = ProviderRegistry((candidate("html", provider),))
    installed = registry.get(registry.ids[0])

    view = ViewProject("dashboard", tmp_path, tmp_path / "view.toml", installed.key, {})
    inspected = installed.inspect(inspection_request(view))

    (render,) = inspected.renders
    assert len(render.cells) == 200
