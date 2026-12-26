"""Build an HTML page and render the summary it shows from two notebooks."""

from __future__ import annotations

from pathlib import PurePosixPath

from marimo_studio.view_providers import (
    BuildInput,
    BuildRequest,
    BuildResult,
    InspectionRequest,
    ProjectInspection,
    ProviderAvailability,
    ProviderInfo,
    ProviderStarter,
    Render,
    RenderFile,
    RenderRequest,
    RenderResult,
    RenderValue,
    SourceDocument,
    SourceLocation,
    StarterContext,
    StarterPlan,
    copy_inputs,
    html_sites,
)

_PAGE = PurePosixPath("index.html")
_SUMMARY = PurePosixPath("summary.html")
_READS = ("doubled", "rates:doubled")
_VALUES = tuple(RenderValue(read, SourceLocation(_SUMMARY, 1, 1)) for read in _READS)


class SummaryProvider:
    info = ProviderInfo(
        title="E2E summary",
        summary="Shows one HTML page with a summary rendered from two notebooks.",
    )

    def availability(self) -> ProviderAvailability:
        return ProviderAvailability(True, version="1.0.0")

    def starters(self) -> tuple[ProviderStarter, ...]:
        return ()

    def create(
        self,
        starter: ProviderStarter,
        context: StarterContext,
    ) -> StarterPlan:
        del context
        raise ValueError(f"Unknown starter {starter.key!r}")

    def inspect(self, request: InspectionRequest) -> ProjectInspection:
        source = request.project.root / _PAGE
        sites, diagnostics = html_sites(_PAGE, source.read_bytes())
        return ProjectInspection(
            documents=(
                SourceDocument(_PAGE, "html", "edit"),
                SourceDocument(_SUMMARY, "html", "edit"),
            ),
            inputs=(BuildInput(_PAGE, "file"), BuildInput(_SUMMARY, "file")),
            sites=sites,
            renders=(Render(_SUMMARY, _VALUES),),
            diagnostics=diagnostics,
        )

    def build(self, request: BuildRequest) -> BuildResult:
        copy_inputs(request, request.template_root)
        page = (request.project.root / _PAGE).read_bytes()
        (request.staging_root / _PAGE).write_bytes(page)
        return BuildResult(_PAGE)

    def render(self, request: RenderRequest) -> RenderResult:
        text = (request.template_root / _SUMMARY).read_text("utf-8")
        for read in _READS:
            text = text.replace(f"{{{read}}}", str(request.values.get(read)))
        (request.output_root / _SUMMARY).write_text(text, "utf-8")
        return RenderResult((RenderFile(_SUMMARY, "text/html"),), _SUMMARY)


summary_provider = SummaryProvider()
