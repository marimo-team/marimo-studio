"""`export` and `serve` record a notebook on a running host in the state it
has, and run nothing there."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar, cast

import httpx
import pytest
from marimo_export import open_recording
from marimo_export.host import HostClient

from marimo_studio import _composition
from marimo_studio._delivery.progress import StaticExportProgress
from marimo_studio._gateway.startup import OpenRun, Ran
from marimo_studio._host.notebooks import NotebookRef
from marimo_studio._protocol import protocol
from marimo_studio._serving import serving
from marimo_studio._upstream.connection import start_upstream
from marimo_studio._upstream.discovery import (
    Listing,
    Locator,
)
from marimo_studio._upstream.marimo import MarimoHost
from marimo_studio._upstream.port import (
    Launch,
    Target,
    UpstreamHost,
)
from marimo_studio.errors import ConfigurationError, ExportError

from ..cli.test_export import states_notebook_in
from ..gateway.asgi_support import redeem
from ..live_support import KERNEL_MARIMO, MARIMO, SMALL, environment
from ..paper_support import paper_workspace

MAIN = """#import "marimo.typ": marimo_value
Total: #marimo_value("value", default: 0)
"""
REF = NotebookRef("nb-1")

live = [
    pytest.mark.marimo_host,
    pytest.mark.xdist_group("marimo-host"),
    pytest.mark.skipif(os.name != "posix", reason="live hosts are verified on POSIX"),
]


async def exported(course: Path, output: Path, **bindings: NotebookRef) -> None:
    await _composition.export_views(
        course, output, Launch(MARIMO), force=False, attach={**bindings}
    )


def readers(course: Path, launch: Launch, **bindings: NotebookRef):
    return _composition.compose_readers(
        course,
        launch,
        host="127.0.0.1",
        port=0,
        origin=None,
        base="",
        password=None,
        limit=1,
        idle=60,
        copy_limit=1_000_000_000,
        attach={**bindings},
    )


@pytest.mark.anyio
async def test_states_that_set_controls_are_refused_for_a_running_notebook(
    tmp_path: Path,
) -> None:
    course = paper_workspace(tmp_path / "course", SMALL, MAIN)
    (course / "views/plain/states.lab.yaml").write_text(
        "default_state: high\nstates:\n  high: {threshold: 9}\n"
    )

    with pytest.raises(
        ExportError, match="would move the controls of the running notebook"
    ):
        await exported(course, tmp_path / "out", lab=REF)

    assert not (tmp_path / "out").exists()


@pytest.mark.anyio
async def test_a_readers_private_copy_of_a_running_notebook_is_refused(
    tmp_path: Path,
) -> None:
    course = paper_workspace(tmp_path / "course", SMALL, MAIN)

    with pytest.raises(ConfigurationError, match="which needs its file") as error:
        async with readers(course, Launch(MARIMO), lab=REF):
            pytest.fail("Readers got a copy of a running notebook")

    assert 'delivery = "recorded" in [sources.lab]' in str(error.value)
    assert "Leave out its --attach lab=, or set" in str(error.value)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("source", "place"),
    [("lab", "[sources.lab] of studio.toml"), (None, "studio.toml")],
)
async def test_a_notebook_the_configuration_attaches_names_that_setting(
    tmp_path: Path, source: str | None, place: str
) -> None:
    """Nobody passed --attach here, so no message tells them to leave it out."""
    course = paper_workspace(tmp_path / "course", SMALL, MAIN)
    config = course / "studio.toml"
    text = config.read_text(encoding="utf-8")
    hub = '\n[hosts.hub]\nurl = "https://hub.example/api"\ntoken_env = "HUB_TOKEN"\n'
    attach = 'attach = "hub/nb-1"\n'
    if source is None:
        text = attach + text
        for view in ("paper", "plain"):
            manifest = course / "views" / view / "view.toml"
            manifest.write_text(
                manifest.read_text(encoding="utf-8").replace("[sources.lab]", "")
            )
    else:
        text = text.replace('notebook = "lab.py"\n', attach)
    config.write_text(text + hub, encoding="utf-8")

    with pytest.raises(ConfigurationError, match="which needs its file") as error:
        async with readers(course, Launch(MARIMO)):
            pytest.fail("Readers got a copy of a running notebook")

    assert f"Replace attach with notebook in {place}, or set" in str(error.value)
    assert "--attach" not in str(error.value)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("bindings", "message"),
    [
        ({"theory": REF}, "no notebook of that name"),
        ({"lab": NotebookRef("nb-absent")}, "No marimo on this machine serves"),
        ({}, "Pass --attach lab=NOTEBOOK_ID"),
    ],
)
async def test_a_source_needs_a_notebook_that_runs(
    tmp_path: Path, bindings: dict[str, NotebookRef], message: str
) -> None:
    course = paper_workspace(tmp_path / "course", SMALL, MAIN)
    config = course / "studio.toml"
    config.write_text(config.read_text().replace('notebook = "lab.py"\n', ""))

    with pytest.raises(ConfigurationError, match=message):
        await exported(course, tmp_path / "out", **bindings)


@pytest.mark.anyio
async def test_a_binding_names_the_file_its_source_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    course = paper_workspace(
        tmp_path / "course", SMALL, MAIN, lab='delivery = "recorded"\n'
    )
    other = tmp_path / "copy" / "lab.py"
    other.parent.mkdir()
    other.write_text(SMALL, encoding="utf-8")

    @asynccontextmanager
    async def listed(*_args: object) -> AsyncGenerator[object]:
        yield Listing({"host-1": (Target("host-1", REF, "lab", other),)}), {}

    monkeypatch.setattr(Locator, "probe", listed)
    launch = Launch(MARIMO)

    refusals = []
    for use in (
        lambda: _composition.compose_host(
            course, launch, serve=serving, attach={"lab": REF}
        ),
        lambda: readers(course, launch, lab=REF),
    ):
        with pytest.raises(ConfigurationError) as refused:
            async with use():
                pytest.fail("The source reads another notebook")
        refusals.append(str(refused.value))
    with pytest.raises(ConfigurationError) as refused:
        await exported(course, tmp_path / "out", lab=REF)
    refusals.append(str(refused.value))

    for refusal in refusals:
        assert f"is {other}, not {course / 'lab.py'}" in refusal
        assert "--attach lab=NOTEBOOK_ID" in refusal


def render_of(page: Path) -> dict[str, Any]:
    """The one render made with the page's recordings."""
    index = json.loads((page / "_studio/renders/index.json").read_text())
    (render,) = index["renders"]
    assert render["sources"] == ["lab"]
    (record,) = index["records"]
    (file,) = record["bundle"]["files"]
    assert (page / file["url"]).read_bytes().startswith(b"%PDF-")
    return record


@dataclass(frozen=True)
class Running:
    course: Path
    launch: Launch
    host: UpstreamHost
    notebook: protocol.NotebookId
    ref: NotebookRef

    async def state(self) -> list[tuple[str, str]]:
        """The runtimes, runs and cell executions the author's notebook has."""
        snapshot = await self.host.notebook(self.notebook)
        return [
            *(
                ("runtime", str(item.runtime.id))
                for item in snapshot.messages("runtime", protocol.RuntimeMessage)
            ),
            *(
                ("execution", str(item.execution.id))
                for item in snapshot.messages("execution", protocol.ExecutionMessage)
                if item.execution.cell_id is not None
            ),
        ]

    @property
    def client(self) -> HostClient:
        assert isinstance(self.host, MarimoHost)
        return self.host.client

    async def export(self, output: Path) -> None:
        await _composition.export_views(
            self.course, output, self.launch, force=False, attach={"lab": self.ref}
        )

    async def lacking(self) -> dict[str | None, str]:
        """What `open` says the pages lack."""
        async with _composition.compose_host(
            self.course, self.launch, serve=serving, attach={"lab": self.ref}
        ) as assembly:
            return dict(assembly.lacking)

    async def edit(self, name: str, old: str, new: str) -> None:
        """Edit a cell as an author does, and run nothing."""
        (cell,) = [cell for cell in await self._cells() if cell["name"] == name]
        content = {key: cell[key] for key in ("id", "name", "config")}
        change = {
            "kind": "replace_cell",
            "base_etag": cell["etag"],
            "cell": {**content, "code": cell["code"].replace(old, new)},
        }
        await self.client.edit(self.notebook, [change])

    async def run_only(self, name: str) -> None:
        """Run one cell alone, as an author does cell by cell."""
        await self.client.start(self.notebook)
        (cell,) = [cell for cell in await self._cells() if cell["name"] == name]
        run = await self.client.run(self.notebook, [{"id": cell["id"]}])
        await self.client.follow_run(self.notebook, run["id"])

    async def _cells(self) -> list[dict[str, Any]]:
        return [
            event.data["cell"]
            for event in await self.client.snapshot(self.notebook, kinds=("cell",))
            if event.kind == "cell"
        ]


@asynccontextmanager
async def running(
    root: Path, *, ran: bool = True, lab: str = "", notebook: str = SMALL
) -> AsyncGenerator[Running]:
    """A workspace beside a marimo host its author runs, which names no
    notebook file for the source."""
    course = paper_workspace(root / "course", notebook, MAIN, lab=lab)
    authored = root / "authored" / "lab.py"
    authored.parent.mkdir()
    (course / "lab.py").rename(authored)
    config = course / "studio.toml"
    config.write_text(config.read_text().replace('notebook = "lab.py"\n', ""))
    env = environment(root / "state")
    async with start_upstream(authored, Launch(MARIMO, environment=env)) as (host, ids):
        if ran:
            assert isinstance(await OpenRun(host, ids[0]).run(), Ran)
        (target,) = (await Locator(environment=env).listing()).targets
        # The command fails, so nothing Studio starts can stand in for the host.
        launch = Launch(("sh", "-c", "exit 1"), environment=env)
        yield Running(course, launch, host, ids[0], target.ref)


class TestLive:
    pytestmark: ClassVar = [pytest.mark.anyio, *live]

    async def test_export_records_a_running_notebook_as_it_is(
        self, tmp_path: Path
    ) -> None:
        output = tmp_path / "out"
        steps: list[StaticExportProgress] = []
        async with running(tmp_path) as author:
            before = await author.state()
            result = await _composition.export_views(
                author.course,
                output,
                author.launch,
                force=False,
                attach={"lab": author.ref},
                progress=steps.append,
            )
            assert await author.state() == before

        assert result.warnings == ()
        plain = open_recording(output / "plain/sources/lab").state()
        assert plain.read_names == ("value",)
        render = render_of(output / "paper")
        assert render["state"]["status"] == "ready"
        provenance = json.loads((output / "_marimo-studio/provenance.json").read_text())
        assert provenance["sources"]["lab"]["notebook"] is None
        kinds = [(step.view, step.event.kind) for step in steps]
        assert kinds[:2] == [("paper", "build_started"), ("paper", "build_finished")]
        assert ("plain", "state_recorded") in kinds
        assert kinds[-1] == (None, "bundle_finished")

    async def test_a_running_notebook_without_results_is_refused(
        self, tmp_path: Path
    ) -> None:
        async with running(tmp_path, ran=False) as author:
            with pytest.raises(ExportError, match="has no results to record"):
                await author.export(tmp_path / "out")
            assert await author.lacking() == {"lab": "results"}
            assert await author.state() == []

    async def test_a_render_of_outdated_results_is_refused(
        self, tmp_path: Path
    ) -> None:
        async with running(tmp_path, lab='delivery = "recorded"\n') as author:
            await author.edit("answer", "40 + 2", "40 + 3")
            with pytest.raises(ExportError) as refused:
                await author.export(tmp_path / "out")
            launch = Launch((MARIMO[0],), environment=author.launch.environment)
            with pytest.raises(ExportError) as unserved:
                async with readers(author.course, launch, lab=author.ref):
                    pytest.fail("Readers got a render of outdated results")

        for error in (refused.value, unserved.value):
            assert "record paper: Cell 'answer' has outdated results" in str(error)
            assert "leave out its --attach" in error.public_hint
        assert not (tmp_path / "out").exists()

    async def test_a_shown_cell_that_has_not_run_is_refused(
        self, tmp_path: Path
    ) -> None:
        notebook = SMALL.replace(
            "@app.cell\n",
            "@app.cell\ndef other():\n    1\n    return\n\n\n@app.cell\n",
            1,
        )
        async with running(tmp_path, ran=False, notebook=notebook) as author:
            await author.run_only("other")
            with pytest.raises(ExportError, match="cell 'answer'") as refused:
                await author.export(tmp_path / "out")

        assert "leave out its --attach" in refused.value.public_hint

    async def test_a_source_whose_runtime_has_ended_says_so(
        self, tmp_path: Path
    ) -> None:
        async with running(tmp_path) as author:
            lacking = [await author.lacking()]
            await author.client.stop(author.notebook)
            lacking.append(await author.lacking())
            with pytest.raises(ExportError, match="no live runtime to render paper"):
                await author.export(tmp_path / "out")

        assert lacking == [{}, {"lab": "runtime"}]

    async def test_an_output_whose_file_the_host_keeps_is_refused(
        self, tmp_path: Path
    ) -> None:
        notebook = SMALL.replace(
            "    value\n",
            "    import marimo as mo\n"
            "    mo.image(b'\\x89PNG\\r\\n\\x1a\\n' + bytes(4096))\n",
            1,
        )
        async with running(tmp_path, notebook=notebook) as author:
            with pytest.raises(ExportError, match="file") as error:
                await author.export(tmp_path / "out")
        assert "leave out its --attach" in error.value.public_hint
        assert not (tmp_path / "out").exists()

    async def test_readers_share_the_results_of_a_running_notebook(
        self, tmp_path: Path
    ) -> None:
        async with running(tmp_path, lab='delivery = "recorded"\n') as author:
            before = await author.state()
            launch = Launch((MARIMO[0],), environment=author.launch.environment)
            async with AsyncExitStack() as stack:
                served = await stack.enter_async_context(
                    readers(author.course, launch, lab=author.ref)
                )
                transport = httpx.ASGITransport(served.gateway)
                async with httpx.AsyncClient(
                    transport=transport, base_url=served.url
                ) as http:
                    page = await http.get(
                        "/paper/",
                        headers={
                            "Sec-Fetch-Site": "none",
                            "Sec-Fetch-Mode": "navigate",
                        },
                    )
                    recorded = await http.get(
                        "/paper/sources/lab/recording.json",
                        headers={"Sec-Fetch-Site": "same-origin"},
                    )
                recordings = served.gateway._views._recordings
                assert recordings is not None
                render = render_of(recordings.directory / "paper")
            assert await author.state() == before

        assert page.status_code == 200
        assert recorded.status_code == 200
        assert render["state"]["status"] == "ready"

    async def test_a_page_shows_the_render_of_a_source_studio_starts(
        self, tmp_path: Path
    ) -> None:
        course = paper_workspace(tmp_path / "course", SMALL, MAIN)
        launch = Launch(MARIMO, environment=environment(tmp_path / "state"))
        async with _composition.compose_host(course, launch, serve=serving) as assembly:
            origin = assembly.views[0].origin
            async with httpx.AsyncClient(
                base_url=origin,
                trust_env=False,
                timeout=60,
                headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            ) as http:
                await redeem(http, assembly.views[0].url)
                file = None
                async with http.stream("GET", "/paper/_studio/events") as response:
                    async for line in response.aiter_lines():
                        if '"status":"ready"' in line:
                            render = json.loads(line.removeprefix("data: "))["render"]
                            (file,) = render["bundle"]["files"]
                            break
                assert file is not None
                pdf = await http.get(f"/paper/{file['url']}")
        assert pdf.content.startswith(b"%PDF-")

    async def test_each_source_runs_in_the_environment_its_header_declares(
        self, tmp_path: Path
    ) -> None:
        header = (
            "# /// script\n"
            '# requires-python = ">=3.10"\n'
            '# dependencies = ["marimo", "{0}"]\n'
            "# ///\n"
        )
        course = paper_workspace(tmp_path / "course", SMALL, MAIN)
        source = SMALL.replace("value = 40 + 2", "import {0} as module")
        source = source.replace(
            "    value\n", "    value = module.__name__\n    value\n"
        )
        for name, package in (("lab", "iniconfig"), ("theory", "toolz")):
            (course / f"{name}.py").write_text(
                header.format(package) + source.format(package)
            )
        config = course / "studio.toml"
        config.write_text(
            config.read_text() + '[sources.theory]\nnotebook = "theory.py"\n'
        )
        manifest = course / "views/plain/view.toml"
        manifest.write_text(
            manifest.read_text() + '[sources.theory]\ncapabilities = ["values"]\n'
        )
        page = course / "views/plain/index.html"
        page.write_text(
            page.read_text()
            .replace('name="answer"', 'name="lab:answer"')
            .replace('mo-value="value"', 'mo-value="theory:value"')
        )
        output = tmp_path / "out"

        await _composition.export_views(
            course,
            output,
            Launch(MARIMO, ("--sandbox",), environment=environment(tmp_path / "state")),
            force=False,
        )

        for name, package in (("lab", "iniconfig"), ("theory", "toolz")):
            state = open_recording(output / f"plain/sources/{name}").state()
            outcomes = [
                cast("Any", event.data)["execution"]["state"]["outcome"]["kind"]
                for event in state.snapshot().events
                if event.kind == "execution"
            ]
            assert outcomes == ["succeeded"], package

    async def test_every_view_of_a_notebook_exports_as_each_does_alone(
        self, tmp_path: Path
    ) -> None:
        notebook = states_notebook_in(tmp_path)
        launch = Launch(KERNEL_MARIMO, environment=environment(tmp_path / "state"))

        await _composition.export_views(notebook, tmp_path / "all", launch, force=False)
        await _composition.export_views(
            notebook, tmp_path / "one", launch, view="states", force=False
        )

        together = open_recording(tmp_path / "all/states")
        alone = open_recording(tmp_path / "one")
        assert len(together.states) > 1
        assert [state.inputs for state in together.states] == [
            state.inputs for state in alone.states
        ]
        assert together.state().read_names == alone.state().read_names
        assert (tmp_path / "all/index.html").is_file()
