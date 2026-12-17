"""Decode a cell output's media for a render that reads it."""

from __future__ import annotations

import base64
import json

from marimo_export import is_text
from marimo_export.values import Representation

MIMEBUNDLE = "application/vnd.marimo+mimebundle"
MAX_OUTPUT_BYTES = 5_000_000


def output_representation(
    mimetype: str,
    data: object,
    accept: tuple[str, ...] = (),
) -> Representation | None:
    """Decode marimo output data as media bytes.

    Without ``accept``, the output must be one media item: a base64 data URL,
    or a mimebundle with one type and its display size. With ``accept``, a
    cell's output, possibly a mimebundle of several types, yields the first
    listed type it carries, and text media may be the text itself. Returns
    None when the output carries no such media.
    """
    size: object = None
    if mimetype == MIMEBUNDLE:
        try:
            bundle = json.loads(data) if isinstance(data, str) else data
        except ValueError:
            return None
        if not isinstance(bundle, dict):
            return None
        bundle = dict(bundle)
        metadata = bundle.pop("__metadata__", None)
        if accept:
            mimetype = next((item for item in accept if item in bundle), "")
        elif len(bundle) == 1:
            (mimetype,) = bundle
        else:
            return None
        data = bundle.get(mimetype)
        size = metadata.get(mimetype) if isinstance(metadata, dict) else None
    elif accept and mimetype not in accept:
        return None
    if not isinstance(data, str):
        return None
    if accept and is_text(mimetype) and not data.startswith("data:"):
        # marimo keeps a cell's text media, such as an object's _repr_svg_, as
        # the text itself, and encodes binary media as data URLs.
        try:
            content = data.encode("utf-8")
        except UnicodeEncodeError:
            return None
    else:
        header, comma, payload = data.partition(",")
        if header != f"data:{mimetype};base64" or not comma:
            return None
        try:
            content = base64.b64decode(payload, validate=True)
        except ValueError:
            return None
    if not content:
        return None
    sizes = size if isinstance(size, dict) else {}
    try:
        return Representation(
            mimetype, content, sizes.get("width"), sizes.get("height")
        )
    except (TypeError, ValueError):
        return None
