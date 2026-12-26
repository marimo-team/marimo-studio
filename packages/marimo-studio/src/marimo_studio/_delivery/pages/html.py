"""Give a view's entry document Studio's page runtime and its revision.

The gateway serves each view at `/<view>/` and inserts three tags at the start
of the entry document's `<head>`, before any authored script. An import map
names the runtime module, and a module script loads it. Their URLs are
relative to the document, so the page works below any path prefix. A classic
script keeps the errors page scripts raise until the runtime starts:

```html
<html data-marimo-studio-revision="sha256:5d2e…" data-marimo-studio-root="./"
  lang="en">
<head>
<script type="importmap" data-marimo-studio-runtime>
{"imports":{"marimo-studio":"./../_studio/assets/runtime.js"}}</script>
<script type="module" src="./../_studio/assets/runtime.js"
  data-marimo-studio-runtime></script>
<script data-marimo-studio-runtime>…</script>
```

`data-marimo-studio-revision` on `<html>` names the revision the document
belongs to, the `revision` of the view's record, and
`data-marimo-studio-root` names the view's root, `/<view>/`, relative to the
document. A document without an `<html>` tag gets one before its `<head>`.

Page code then writes `import { connect } from "marimo-studio"`, and the
module loads once. The runtime can rely on these facts:

- The Studio API for the view answers at `api/marimo/v1` below the view's
  root, with the routes and records of the host API.
- The browser's session cookie authenticates it. Page code holds no token.
  A request without a valid session answers `401` with an `unauthorized`
  problem.
- The catalog stream, `events`, names exactly one notebook, the one the view
  belongs to. That notebook's `operations` list what the view may call.

`data-marimo-studio-sources` holds the notebooks the page reads, as a JSON
object by source name, with the empty name for the notebook the view sits
beside. Each entry may hold:

- `values`: the variable each value `view.toml` declares reads, by value name,
  such as `{"order-counts":"orders"}`. A page host that shows a declared value
  follows that variable's record.
- `snapshot`: the directory of the notebook's recording, relative to the
  document, which the `snapshot` host answers from.
- `browser`: the URL of the configuration the `browser` host runs the notebook
  from, in a worker of the page.

A notebook with neither runs behind the gateway. A named one then answers
below `sources/<name>/` at the view's root.

`exported_document` writes the entry document of an exported view instead. Its
tags name the runtime relative to the document, below
`_marimo-studio/assets/`, so the folder works below any path prefix, and a
`<meta>` tag carries the view's content security policy.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser
from types import MappingProxyType

from htpy import a, meta, nav, script, strong
from markupsafe import Markup

from marimo_studio._delivery.pages.assets import ASSETS_PATH, RUNTIME_ENTRY
from marimo_studio._delivery.pages.policy import view_meta_policy
from marimo_studio.errors import ViewProjectError
from marimo_studio.view_providers import RUNTIME_MODULE

RUNTIME_URL = f"{ASSETS_PATH}/{RUNTIME_ENTRY}"
REVISION_ATTRIBUTE = "data-marimo-studio-revision"
ROOT_ATTRIBUTE = "data-marimo-studio-root"
SOURCES_ATTRIBUTE = "data-marimo-studio-sources"

PageSources = Mapping[str | None, Mapping[str, object]]
"""How a page reaches each notebook it reads, by source."""
HEADERS_ATTRIBUTE = "data-marimo-studio-headers"
NO_HEADERS: Mapping[str, str] = MappingProxyType({})

EXPORT_ROOT = "_marimo-studio"
"""The directory of an exported view that holds Studio's files. Artifacts
cannot use the name."""
EXPORT_ASSETS = f"{EXPORT_ROOT}/assets"
BROWSER_CONFIGURATION = f"{EXPORT_ROOT}/browser/configuration.json"

# Browsers refuse module scripts on file:// pages, so an exported view opened
# from disk shows its authored HTML without notebook results. A classic
# script still runs there and says how to serve the folder.
_FILE_NOTICE = (
    "if(location.protocol==='file:')addEventListener('DOMContentLoaded',()=>{"
    "const n=document.createElement('p');n.setAttribute('role','alert');"
    "n.dataset.marimoStudioFileNotice='';"
    "n.textContent='This page needs a web server. Browsers block its scripts "
    "on file:// pages. Serve this folder over HTTP, for example with "
    "python -m http.server, and open the address it prints.';"
    "n.style.cssText='margin:1rem;padding:.75rem 1rem;border-inline-start:3px "
    "solid #b7791f;background:#fffbeb;color:#422006;font:14px/1.5 system-ui,"
    "sans-serif';document.body.prepend(n)});"
)


# The browser runs a page's classic scripts while it parses the page, before
# the runtime module. This script keeps the errors they raise, and
# `followPageErrors` in the page runtime takes them when the module starts.
_EARLY_ERRORS = (
    "{const kept=[],types=['error','unhandledrejection'],"
    "keep=(event)=>{if(kept.length<20)kept.push(event)};"
    "for(const type of types)addEventListener(type,keep);"
    "globalThis.marimoStudioErrors=()=>{"
    "for(const type of types)removeEventListener(type,keep);return kept}}"
)


def runtime_tags(url: str) -> str:
    """The import map and module script that load the page runtime from `url`,
    and the script that keeps page errors until it starts."""
    imports = json.dumps(
        {"imports": {RUNTIME_MODULE: url}}, separators=(",", ":")
    ).replace("<", "\\u003c")
    import_map = script({"type": "importmap", "data-marimo-studio-runtime": True})[
        Markup(imports)
    ]
    module = script({"type": "module", "src": url, "data-marimo-studio-runtime": True})
    errors = script({"data-marimo-studio-runtime": True})[Markup(_EARLY_ERRORS)]
    return f"{import_map}{module}{errors}"


class _Head(HTMLParser):
    def __init__(self, source: str) -> None:
        super().__init__(convert_charrefs=False)
        self._line_starts = [0]
        # HTMLParser advances lines only at LF, including in mixed Windows output.
        for line in source.split("\n"):
            self._line_starts.append(self._line_starts[-1] + len(line) + 1)
        self.body_start: int | None = None
        self.html_start: int | None = None
        self.open_start: int | None = None
        self.open_end: int | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        text = self.get_starttag_text()
        if text is None:
            return
        line, column = self.getpos()
        start = self._line_starts[line - 1] + column
        if tag == "body" and self.body_start is None:
            self.body_start = start + len(text)
        elif tag == "html" and self.html_start is None and self.open_end is None:
            self.html_start = start
        elif tag == "head" and self.open_end is None:
            self.open_start = start
            self.open_end = start + len(text)


def headers_attribute(headers: Mapping[str, str]) -> dict[str, str]:
    """The attribute that names the `headers` a document's requests carry."""
    if not headers:
        return {}
    return {HEADERS_ATTRIBUTE: json.dumps(dict(headers), separators=(",", ":"))}


def _source_attribute(sources: PageSources) -> dict[str, str]:
    named = {name or "": dict(entry) for name, entry in sources.items()}
    return {SOURCES_ATTRIBUTE: json.dumps(named, separators=(",", ":"))}


@dataclass(frozen=True)
class Navigation:
    """The bar on every page of a workspace with a title: the title, and each
    page's title by view name, in order."""

    title: str
    pages: Mapping[str, str]


def page_document(
    document: str,
    sources: PageSources,
    *,
    revision: str,
    root: str,
    navigation: tuple[Navigation, str] | None = None,
    headers: Mapping[str, str] = NO_HEADERS,
) -> str:
    """The entry document of a served view: the runtime tags right after its
    `<head>` tag, and on `<html>` the `revision`, the view's `root`, what
    `sources` says of each notebook, and the `headers` the page's requests
    carry. `root` is relative to the document and ends in `/`. `navigation`
    holds the bar and the view the page belongs to.

    Raises `ViewProjectError` when the document has no `<head>`, or no
    `<body>` for the bar.
    """
    attributes = {
        REVISION_ATTRIBUTE: revision,
        ROOT_ATTRIBUTE: root,
        **_source_attribute(sources),
        **headers_attribute(headers),
    }
    # The view's root sits one directory below the gateway's.
    tags, bar = _navigation(root, navigation)
    tags = f"{runtime_tags(f'{root}..{RUNTIME_URL}')}{tags}"
    return _inserted(document, tags, attributes, navigation=bar)


def _navigation(
    root: str, navigation: tuple[Navigation, str] | None
) -> tuple[str, str]:
    """The style and the element of the bar, both empty without one."""
    if navigation is None:
        return "", ""
    workspace, page = navigation
    links = [
        a(href=f"{root}../{name}/", aria_current="page" if name == page else None)[
            label
        ]
        for name, label in workspace.pages.items()
    ]
    bar = nav({"aria-label": "Views", "data-studio-navigation": True})[
        strong[workspace.title], links
    ]
    style = " ".join(_NAV_STYLE.split())
    return f"<style>{style}</style>", str(bar)


_NAV_STYLE = """
[data-studio-navigation] {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: .25rem 1.25rem;
  padding: .5rem max(4%, (100% - 69rem) / 2);
  border-bottom: 1px solid color-mix(in srgb, currentColor 16%, transparent);
  font: 500 .9rem/1.4 system-ui, sans-serif;
  overflow-wrap: anywhere;
}
[data-studio-navigation] strong { margin-inline-end: auto; }
[data-studio-navigation] a {
  display: inline-flex;
  align-items: center;
  min-height: 2.75rem;
  color: inherit;
  text-decoration: none;
}
[data-studio-navigation] :is(a:hover, [aria-current]) {
  text-decoration: underline;
  text-underline-offset: .4em;
}
"""


def exported_document(
    document: str,
    sources: PageSources,
    *,
    revision: str,
    assets: str,
    navigation: tuple[Navigation, str] | None = None,
) -> str:
    """The entry document of an exported view: `page_document` with every URL
    relative to the document, `assets` naming the directory of Studio's files,
    the notice a `file://` page shows, and the view's content security policy,
    first in `<head>`."""
    notice = script({"data-marimo-studio-runtime": True})[Markup(_FILE_NOTICE)]
    style, bar = _navigation("./", navigation)
    tags = f"{runtime_tags(f'./{assets}/{RUNTIME_ENTRY}')}{notice}{style}"
    attributes = {REVISION_ATTRIBUTE: revision, **_source_attribute(sources)}
    loaded = _inserted(document, tags, attributes, navigation=bar)
    policy = meta(
        {"http-equiv": "content-security-policy"},
        content=view_meta_policy(
            loaded, browser=any("browser" in item for item in sources.values())
        ),
    )
    return _inserted(loaded, str(policy), {})


def _inserted(
    document: str, tags: str, attributes: dict[str, str], *, navigation: str = ""
) -> str:
    """Insert `tags` right after the `<head>` tag, and `attributes` first on
    the `<html>` tag, adding one before `<head>` when the document has none."""
    head = _Head(document)
    head.feed(document)
    head.close()
    if head.open_start is None or head.open_end is None:
        raise ViewProjectError("HTML document must contain <head>")
    named = " ".join(f'{name}="{escape(value)}"' for name, value in attributes.items())
    if navigation:
        if head.body_start is None or head.body_start < head.open_end:
            raise ViewProjectError("A view needs a <body> for the navigation bar")
        offset = head.body_start
        document = f"{document[:offset]}{navigation}{document[offset:]}"
    offset = head.open_end
    # The tags add no line, so a line a browser reports in the page is the
    # line in the view's source.
    document = f"{document[:offset]}{tags}{document[offset:]}"
    if not named:
        return document
    if head.html_start is None:
        start = head.open_start
        return f"{document[:start]}<html {named}>{document[start:]}"
    # Right after `<html`, so the attributes come before any authored one.
    name_end = head.html_start + len("<html")
    return f"{document[:name_end]} {named}{document[name_end:]}"
