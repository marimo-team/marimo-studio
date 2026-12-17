from __future__ import annotations

import base64
import json

import pytest
from marimo_export.values import Representation

from marimo_studio._renders.output_media import output_representation

PDF = Representation("application/pdf", b"%PDF-1.7 figure")
SVG = Representation("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"/>')
PNG = Representation("image/png", b"\x89PNG\r\n\x1a\n figure", 300, 200)


def _data_url(representation: Representation) -> str:
    encoded = base64.b64encode(representation.data).decode("ascii")
    return f"data:{representation.media_type};base64,{encoded}"


@pytest.mark.parametrize("representation", [PDF, SVG])
def test_a_data_url_output_decodes_to_its_media(
    representation: Representation,
) -> None:
    output = output_representation(representation.media_type, _data_url(representation))

    assert output == representation


def test_a_sized_image_mimebundle_decodes_with_its_display_size() -> None:
    bundle = {
        "image/png": _data_url(PNG),
        "__metadata__": {"image/png": {"width": 300, "height": 200}},
    }

    output = output_representation(
        "application/vnd.marimo+mimebundle", json.dumps(bundle)
    )

    assert output == PNG


@pytest.mark.parametrize(
    ("mimetype", "data"),
    [
        ("text/html", "<b>native output</b>"),
        ("image/png", "data:image/png;base64,%%"),
        ("image/png", "data:image/svg+xml;base64,PHN2Zy8+"),
        ("image/png", b"\x89PNG"),
        ("application/vnd.marimo+mimebundle", "{"),
        (
            "application/vnd.marimo+mimebundle",
            json.dumps({"image/png": _data_url(PNG), "image/svg+xml": _data_url(SVG)}),
        ),
    ],
)
def test_other_output_data_carries_no_representation(
    mimetype: str, data: object
) -> None:
    assert output_representation(mimetype, data) is None


@pytest.mark.parametrize(
    "mimetype",
    ["image/svg+xml", "application/vnd.marimo+mimebundle"],
)
def test_a_cell_svg_kept_as_text_decodes_for_an_accepting_render(
    mimetype: str,
) -> None:
    # marimo keeps an object's _repr_svg_ as the markup itself.
    markup = SVG.data.decode()
    data = json.dumps({"image/svg+xml": markup}) if "mimebundle" in mimetype else markup

    media = output_representation(mimetype, data, ("image/png", "image/svg+xml"))

    assert media == SVG
    assert output_representation("image/svg+xml", markup) is None
