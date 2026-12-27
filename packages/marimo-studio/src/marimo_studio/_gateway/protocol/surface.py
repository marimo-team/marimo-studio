"""What the clients of one entry point into the Studio API reach.

The gateway serves the API on two kinds of surface. The host surface at
`/api/marimo/v1` admits bearer clients and reaches every notebook. Each
view surface at `/<view>/api/marimo/v1` admits the browser session and
reaches the opened notebook alone, narrowed to the view's grant. Both run
the same routing, authorization, forwarding, and relay with their own
`Surface`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass, field

from marimo_studio._gateway.protocol import frames
from marimo_studio._gateway.protocol.disclosure import SEEDED, Results
from marimo_studio._gateway.protocol.frames import OwnAttachments
from marimo_studio._gateway.protocol.grants import WIDGETS, Access
from marimo_studio._gateway.protocol.shown import (
    Answered,
    Call,
    Mounted,
    references,
)
from marimo_studio._host.capability import ByID, Caller
from marimo_studio._host.errors import Forbidden, Unreachable
from marimo_studio._host.keys import RequestKey
from marimo_studio._host.rendered import widgets_of
from marimo_studio._protocol import protocol
from marimo_studio._upstream.port import Frame, UpstreamHost

HOST = "host"
"""The name of the host surface."""


Decide = Callable[[Frame], Awaitable[Frame | None]]
"""The frame a client receives in place of one upstream frame, or None."""


@dataclass(frozen=True)
class Surface:
    """`name` is `host` or `view:<view>`. `access` bounds the operations a
    client reaches. `notebook`, when set, is the only notebook it may address
    or see in a stream. `own` holds the ids of Studio's own attachments, shared
    by every surface of one gateway. `answered` holds the widgets that answers
    to this surface's clients showed."""

    name: str
    access: Access
    notebook: str | None = None
    own: OwnAttachments = field(default_factory=OwnAttachments, compare=False)
    answered: Answered = field(default_factory=Answered, compare=False)

    def sees(self, notebook_id: str) -> bool:
        return self.notebook is None or notebook_id == self.notebook

    def decide(
        self,
        frame: Frame,
        catalog: frames.CatalogScope | None = None,
        results: Results | None = None,
    ) -> Frame | None:
        """The frame a client of this surface receives in place of `frame`.

        `catalog` is the per-stream scope of a view's catalog route, and
        `results` the cells and executions a notebook stream has shown.
        """
        return frames.relay(
            frame, self.access, self.notebook, self.own, catalog, results
        )

    async def rule(self, host: UpstreamHost, notebook_id: str | None) -> Decide:
        """What a client of this surface receives of one stream of `host`: a
        notebook's, or the catalog without `notebook_id`.

        It reads what `decide` needs of `host` before the stream starts, and
        again after a `reset`: the catalog a view may see, or the notebook's
        cells and executions, so that items a resumed stream replays find
        their cell. It also reads them again for a result whose cell the
        stream has not named yet.
        """
        catalog: frames.CatalogScope | None = None
        results: Results | None = None

        async def read() -> None:
            nonlocal catalog, results
            if notebook_id is None:
                if self.notebook is not None:
                    seen = (await host.catalog()).frames
                    catalog = frames.CatalogScope(self.notebook, seen)
            elif not self.access.grant.whole:
                results = await self.results(host, protocol.NotebookId(notebook_id))

        async def decide(frame: Frame) -> Frame | None:
            relayed = self.decide(frame, catalog, results)
            if frame.event == "reset":
                await read()
            elif results is not None and results.unplaced:
                await read()
                results.place(frame)
                relayed = self.decide(frame, catalog, results)
            return relayed

        await read()
        return decide

    async def results(
        self, host: UpstreamHost, notebook_id: protocol.NotebookId
    ) -> Results:
        """The results of the notebook as `host` now holds them."""
        async with host.events(notebook_id, kinds=SEEDED) as stream:
            seen: list[Frame] = []
            async for frame in stream:
                if frame.event == "ready":
                    return Results(seen, self.answered)
                seen.append(frame)
        raise Unreachable("The host ended the notebook stream before `ready`")

    def caller(self, host: UpstreamHost, notebook_id: str) -> Caller:
        """A client of this surface that addresses the notebook, for a handler."""
        shown = ShownWidgets(self, host, protocol.NotebookId(notebook_id))
        return Caller(self.name, self.access.grant, shown)

    @property
    def translates_widgets(self) -> bool:
        """Whether a widget operation may need marimo's raw notifications."""
        return any(
            self.access.check(operation) is None
            for operation in WIDGETS - self.access.offered
        )


@dataclass(frozen=True)
class ShownWidgets:
    """`_host.capability.Shown` over what `host` holds of one notebook."""

    surface: Surface
    host: UpstreamHost
    notebook_id: protocol.NotebookId

    def value(
        self,
        name: str,
        variable_id: protocol.ItemId,
        execution_id: protocol.ExecutionId,
        media: protocol.Media,
    ) -> None:
        self.surface.answered.values[name] = (
            variable_id,
            Mounted(execution_id, widgets_of(media.mimetype, media.data)),
        )

    def lens(self, media: protocol.Media | None) -> None:
        self.surface.answered.lens = (
            frozenset()
            if media is None
            else widgets_of(media.mimetype, media.data).models
        )

    async def admit(self, request: ByID, key: RequestKey) -> None:
        grant = self.surface.access.grant
        if grant.whole:
            return
        results = await self.surface.results(self.host, self.notebook_id)
        controls = results.shown(grant)
        if isinstance(request, protocol.InvokeFunction):
            _require("control", (request.namespace,), controls)
            self.surface.answered.call(
                key,
                Call(request.namespace, request.name, controls[request.namespace]),
            )
        elif isinstance(request, protocol.SetValues):
            _require("control", request.values, controls)
        else:
            models = results.widgets(grant).models
            _require("widget", (request.model_id,), models)
            if isinstance(request.message, protocol.ModelUpdate):
                # A model a page names in a state it writes would count as shown.
                _require("widget", references(request.message.state), models)

    async def state(self, state: protocol.WidgetState) -> protocol.WidgetState:
        grant = self.surface.access.grant
        if grant.whole:
            return state
        # Read after the state, so an output that shows a new widget is in.
        results = await self.surface.results(self.host, self.notebook_id)
        widgets = results.widgets(grant)
        return protocol.WidgetState(
            runtime_id=state.runtime_id,
            values={
                name: value
                for name, value in state.values.items()
                if name in widgets.controls
            },
            models=self._models(state.models, widgets.models),
        )

    def _models(
        self, state: tuple[protocol.JsonValue, ...], models: frozenset[str]
    ) -> tuple[protocol.JsonValue, ...]:
        """The members of `state`, one notification for each open model, about
        `models` and the models inside them."""
        answered = self.surface.answered
        named: list[tuple[object, protocol.JsonValue]] = []
        for body in state:
            if isinstance(body, dict) and isinstance(
                model := body.get("model_id"), str
            ):
                answered.hear(model, "open", body.get("message"))
                named.append((model, body))
        kept = answered.within(models)
        return tuple(body for model, body in named if model in kept)


def _require(kind: str, ids: Iterable[str], shown: Collection[str]) -> None:
    """Raise `Forbidden` for the first of `ids` that is not in `shown`."""
    for name in ids:
        if name not in shown:
            raise Forbidden(f"This view does not show the {kind} {name}")
