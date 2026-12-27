"""Renders made with a page's recordings: one for each combination of the
states its notebooks were recorded in, in one index for the page."""

from __future__ import annotations

import json
import pickle
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest
from marimo_export import RecordingPlan
from marimo_export.recording import RecordingLimits
from marimo_export.spec import StateSpace

from marimo_studio._artifacts.retention import ArtifactLease
from marimo_studio._delivery.published import PublishedViews
from marimo_studio._providers.builtin.typst import provider
from marimo_studio._renders.capture import Captured
from marimo_studio._renders.recorded import (
    RecordedReads,
    check_combinations,
    planned_states,
    render_states,
)
from marimo_studio._views.build import publish_view
from marimo_studio._views.create import prepare_view
from marimo_studio._workspace.config import load_studio
from marimo_studio.errors import ExportError

from ..helpers import update_notebook_config

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        not provider.availability().available,
        reason="marimo-studio[typst] is unavailable",
    ),
]

MAIN = PurePosixPath("main.typ")
ALONE = """#import "marimo.typ": marimo_value
Own: #marimo_value("total", default: 0)
"""
BOTH = ALONE + '\nAdded: #marimo_value("lab:total", default: 0)\n'


@pytest.fixture
def paper(notebook_path: Path) -> Iterator[ArtifactLease]:
    """A view beside a notebook, whose document also reads notebook `lab`."""
    prepare_view(notebook_path, "paper", starter="marimo-studio/typst:default")
    update_notebook_config(
        notebook_path, lambda config: config.update(sources={"lab": {}})
    )
    root = load_studio(notebook_path).views["paper"].root
    (root / "main.typ").write_text(BOTH, encoding="utf-8")
    with (root / "view.toml").open("a", encoding="utf-8") as manifest:
        manifest.write("\n[sources.lab]\ncapabilities = []\n")
    with publish_view(load_studio(notebook_path).views["paper"], "production") as lease:
        yield lease


def recorded(root: Path, name: str, totals: Mapping[str, int]) -> RecordedReads:
    """What the document read from one notebook in each state of `totals`."""
    states = {}
    for state, total in totals.items():
        path = root / f"{name}-{total}"
        captured = Captured({"total": total}, {}, {}, {("value", "total"): None})
        path.write_bytes(pickle.dumps(captured))
        states[state] = {MAIN: path}
    return RecordedReads(next(iter(totals)), states)


async def test_a_page_holds_the_render_of_each_combination_of_recorded_states(
    paper: ArtifactLease, notebook_path: Path, tmp_path: Path
) -> None:
    page = tmp_path / "page"
    steps: list[tuple[int, int, str]] = []

    records = await render_states(
        "paper",
        PublishedViews(load_studio(notebook_path), {"paper": paper}),
        paper,
        {
            None: recorded(tmp_path, "own", {"default": 1, "low": 2}),
            # `same` reads what `default` does, so they share their renders.
            "lab": recorded(tmp_path, "lab", {"default": 7, "same": 7, "high": 8}),
        },
        page,
        plans=[RecordingPlan()],
        progress=lambda done, total, name: steps.append((done, total, name)),
    )

    index = json.loads((page / "_studio/renders/index.json").read_text())
    (render,) = index["renders"]
    assert (render["source"], render["sources"]) == ("main.typ", [None, "lab"])
    assert [(*entry["states"], entry["record"]) for entry in render["entries"]] == [
        ("default", "default", 0),
        ("default", "same", 0),
        ("default", "high", 1),
        ("low", "default", 2),
        ("low", "same", 2),
        ("low", "high", 3),
    ]
    assert steps == [(done, 6, "main.typ") for done in range(1, 7)]
    assert len(records) == len(index["records"]) == 4
    urls = [record["bundle"]["files"][0]["url"] for record in index["records"]]
    assert len(set(urls)) == 4
    assert all((page / url).read_bytes().startswith(b"%PDF-") for url in urls)
    assert [read["target"] for read in index["records"][0]["bundle"]["reads"]] == [
        "total",
        "lab:total",
    ]


async def test_a_failing_render_names_the_states_it_read(
    paper: ArtifactLease, notebook_path: Path, tmp_path: Path
) -> None:
    broken = load_studio(notebook_path).views["paper"]
    (broken.root / "main.typ").write_text(
        BOTH + '#assert(marimo_value("lab:total", default: 0) != 8, message: "No 8")\n',
        encoding="utf-8",
    )
    lab = replace(
        recorded(tmp_path, "lab", {"default": 7, "matrix-000001": 8}),
        inputs={"matrix-000001": "size=3"},
    )
    with (
        publish_view(broken, "production") as lease,
        pytest.raises(ExportError) as failed,
    ):
        await render_states(
            "paper",
            PublishedViews(load_studio(notebook_path), {"paper": lease}),
            lease,
            {None: recorded(tmp_path, "own", {"default": 1}), "lab": lab},
            tmp_path / "page",
            plans=[RecordingPlan()],
        )

    assert (
        "main.typ could not render for the export in the states default of the "
        "notebook and matrix-000001 (size=3) of lab: "
    ) in str(failed.value)
    assert "No 8" in str(failed.value)


async def test_renders_stay_within_the_largest_budget_of_the_plans(
    paper: ArtifactLease, notebook_path: Path, tmp_path: Path
) -> None:
    async def render(limit: int, page: str) -> int:
        records = await render_states(
            "paper",
            PublishedViews(load_studio(notebook_path), {"paper": paper}),
            paper,
            {
                None: recorded(tmp_path, "own", {"default": 1}),
                "lab": recorded(tmp_path, "lab", {"default": 7, "high": 8}),
            },
            tmp_path / page,
            plans=[
                RecordingPlan(limits=RecordingLimits(total_bytes=1)),
                RecordingPlan(limits=RecordingLimits(total_bytes=limit)),
            ],
        )
        return sum(
            file.size for item in records if item.bundle for file in item.bundle.files
        )

    size = await render(2**29, "fits")
    assert await render(size, "exactly") == size
    with pytest.raises(ExportError, match=r"after 2 of 2") as refused:
        await render(size - 1, "over")

    assert "states.yaml or states.lab.yaml" in refused.value.public_hint


def test_too_many_combinations_name_the_plans_to_narrow(paper: ArtifactLease) -> None:
    def plan(count: int) -> RecordingPlan:
        return RecordingPlan(
            states=StateSpace(
                default_state="matrix-000000", matrix={"level": list(range(count))}
            )
        )

    plans = {None: plan(200), "lab": plan(60)}
    states = planned_states(paper.artifact, plans.get)

    with pytest.raises(ExportError) as refused:
        check_combinations("paper", paper.artifact, states)

    assert states == {None: 200, "lab": 60}
    assert "would make 12,000 rendered files" in str(refused.value)
    assert "200 of the notebook and 60 of lab" in str(refused.value)
    assert "states.yaml or states.lab.yaml" in refused.value.public_hint
    check_combinations("paper", paper.artifact, {None: 200, "lab": 50})
