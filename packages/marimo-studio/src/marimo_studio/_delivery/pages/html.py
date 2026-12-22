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

A view whose notebook runs in the browser also carries
`data-marimo-studio-browser` on `<html>`, naming the configuration the
`browser` host runs the notebook from. The page then answers its Studio API
itself, from a worker.

A view whose `view.toml` declares values carries `data-marimo-studio-values`
on `<html>`, the variable each declared value reads as a JSON object by
value name, such as `{"order-counts":"orders"}`. A page host that shows a
declared value follows that variable's record.

`snapshot_document` and `browser_document` write the entry document of an
exported view instead. Their tags name the runtime relative to the
document, below `_marimo-studio/assets/`, so the folder works below any path
prefix. `data-marimo-studio-snapshot` on `<html>` names the recording's
directory relative to the document and selects the `snapshot` host, or
`data-marimo-studio-browser` names the configuration and selects the
`browser` host, and a `<meta>` tag carries the view's content security
policy.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from html import escape
from html.parser import HTMLParser
from types import MappingProxyType
from typing import Protocol

from htpy import a, meta, nav, script, strong
from markupsafe import Markup

from marimo_studio._delivery.pages.assets import ASSETS_PATH, RUNTIME_ENTRY
from marimo_studio._delivery.pages.policy import view_meta_policy
from marimo_studio.errors import ViewProjectError
from marimo_studio.view_providers import RUNTIME_MODULE

RUNTIME_URL = f"{ASSETS_PATH}/{RUNTIME_ENTRY}"
REVISION_ATTRIBUTE = "data-marimo-studio-revision"
ROOT_ATTRIBUTE = "data-marimo-studio-root"
VALUES_ATTRIBUTE = "data-marimo-studio-values"
HEADERS_ATTRIBUTE = "data-marimo-studio-headers"
NO_HEADERS: Mapping[str, str] = MappingProxyType({})
NO_VARIABLES: Mapping[str, str] = MappingProxyType({})

EXPORT_ROOT = "_marimo-studio"
"""The directory of an exported view that holds Studio's files. Artifacts
cannot use the name."""
EXPORT_ASSETS = f"{EXPORT_ROOT}/assets"
RECORDING = "./"
"""The directory of an exported view's recording, relative to its entry
document: the export folder holds the recording at its root."""
SNAPSHOT_ATTRIBUTE = "data-marimo-studio-snapshot"
BROWSER_CONFIGURATION = f"{EXPORT_ROOT}/browser/configuration.json"
BROWSER_ATTRIBUTE = "data-marimo-studio-browser"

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


def runtime_document(
    document: str,
    revision: str,
    *,
    root: str,
    browser: str | None = None,
    variables: Mapping[str, str] = NO_VARIABLES,
    headers: Mapping[str, str] = NO_HEADERS,
) -> str:
    """Insert the runtime tags right after the document's `<head>` tag, and
    name `revision` and the view's `root` on its `<html>` tag, with the URL
    of the `browser` host's configuration when the notebook runs in the
    browser, the variable each declared value reads, from `variables`, and
    the `headers` every request of the page carries. `root` and `browser`
    are relative to the document, and `root` ends in `/`.

    Raises `ViewProjectError` when the document has no `<head>`.
    """
    attributes = {REVISION_ATTRIBUTE: revision, ROOT_ATTRIBUTE: root}
    if browser is not None:
        attributes[BROWSER_ATTRIBUTE] = browser
    attributes.update(_variables(variables))
    if headers:
        attributes[HEADERS_ATTRIBUTE] = json.dumps(dict(headers), separators=(",", ":"))
    # The view's root sits one directory below the gateway's.
    return _inserted(document, runtime_tags(f"{root}..{RUNTIME_URL}"), attributes)


class Navigation(Protocol):
    @property
    def title(self) -> str: ...

    @property
    def pages(self) -> Mapping[str, str]: ...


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


def site_document(
    document: str,
    *,
    site: Navigation,
    page: str,
    root: str,
    sources: Mapping[str, Mapping[str, object]],
    revision: str | None = None,
) -> str:
    """Bind a page to its sources. Relative links preserve the site's base path."""
    attributes = {
        ROOT_ATTRIBUTE: root,
        "data-marimo-studio-sources": json.dumps(dict(sources), separators=(",", ":")),
    }
    style = " ".join(_NAV_STYLE.split())
    tags = f"{runtime_tags(f'{root}..{RUNTIME_URL}')}<style>{style}</style>"
    if revision is None:
        notice = script({"data-marimo-studio-runtime": True})[Markup(_FILE_NOTICE)]
        tags = f"{tags}{notice}"
    else:
        attributes[REVISION_ATTRIBUTE] = revision
    links = [
        a(href=f"{root}../{name}/", aria_current="page" if name == page else None)[
            label
        ]
        for name, label in site.pages.items()
    ]
    navigation = nav({"aria-label": "Site", "data-studio-navigation": True})[
        strong[site.title], links
    ]
    loaded = _inserted(document, tags, attributes, navigation=str(navigation))
    if revision is not None:
        return loaded
    policy = meta(
        {"http-equiv": "content-security-policy"},
        content=view_meta_policy(loaded, browser=False),
    )
    return _inserted(loaded, str(policy), {})


def snapshot_document(
    document: str, revision: str, variables: Mapping[str, str] = NO_VARIABLES
) -> str:
    """The entry document of an exported view the `snapshot` host answers:
    the runtime tags with URLs relative to the document, the notice a
    `file://` page shows, the attribute that names the recording, the
    variable each declared value reads, and the view's content security
    policy, first in `<head>`.

    Raises `ViewProjectError` when the document has no `<head>`.
    """
    return _exported(document, revision, {SNAPSHOT_ATTRIBUTE: RECORDING}, variables)


def browser_document(
    document: str, revision: str, variables: Mapping[str, str] = NO_VARIABLES
) -> str:
    """The entry document of an exported view whose notebook runs in the
    browser, as `snapshot_document` writes one, with the attribute that
    names the `browser` host's configuration.

    Raises `ViewProjectError` when the document has no `<head>`.
    """
    return _exported(
        document, revision, {BROWSER_ATTRIBUTE: BROWSER_CONFIGURATION}, variables
    )


def _variables(variables: Mapping[str, str]) -> dict[str, str]:
    if not variables:
        return {}
    encoded = json.dumps(dict(sorted(variables.items())), separators=(",", ":"))
    return {VALUES_ATTRIBUTE: encoded}


def _exported(
    document: str,
    revision: str,
    host: dict[str, str],
    variables: Mapping[str, str],
) -> str:
    notice = script({"data-marimo-studio-runtime": True})[Markup(_FILE_NOTICE)]
    tags = f"{runtime_tags(f'./{EXPORT_ASSETS}/{RUNTIME_ENTRY}')}{notice}"
    attributes = {REVISION_ATTRIBUTE: revision, **host, **_variables(variables)}
    loaded = _inserted(document, tags, attributes)
    policy = meta(
        {"http-equiv": "content-security-policy"},
        content=view_meta_policy(loaded, browser=BROWSER_ATTRIBUTE in host),
    )
    return _inserted(loaded, f"{policy}", {})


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
            raise ViewProjectError("A site page needs a <body> for its navigation")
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
