"""The content security policy of a view's entry document.

The gateway sends it as a header, and an exported view carries it in a
`<meta>` tag, which cannot express `frame-ancestors`.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Sequence
from html.parser import HTMLParser


class _InlineScripts(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.texts: list[str] = []
        self._inline = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script":
            self._inline = "src" not in dict(attrs)
            if self._inline:
                self.texts.append("")

    def handle_data(self, data: str) -> None:
        if self._inline:
            self.texts[-1] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._inline = False


def script_hashes(document: str) -> tuple[str, ...]:
    """The CSP source of each inline script in `document`, in order."""
    parser = _InlineScripts()
    parser.feed(document)
    parser.close()
    hashes: list[str] = []
    for text in parser.texts:
        # Browsers normalize line endings before they hash a script.
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        digest = hashlib.sha256(normalized.encode()).digest()
        source = f"'sha256-{base64.b64encode(digest).decode()}'"
        if source not in hashes:
            hashes.append(source)
    return tuple(hashes)


# A view's page is the author's own code, and what it may do with the Studio
# API is bounded by the view's grant. Its policy therefore admits `https:`
# sources, so a page can load libraries from a CDN and fetch remote data, and
# it guards the view session: inline scripts run only by their digests, and
# the page cannot rebase its URLs, post forms off-site, embed plugins, or be
# framed by any page but its own origin's and the frames around it, the
# Studio shell's and, when the shell runs in it, marimo's editor's. It admits
# `'unsafe-eval'` because marimo's output renderer runs Vega, which compiles
# chart expressions with `Function`, and an Altair chart fails to render
# without it. A page whose notebook runs in it also admits `data:` scripts:
# marimo's in-browser host serves an anywidget's module as a `data:` URL.
# `blob:` scripts, fetches, and frames carry the files an exported page reads
# from its recording by digest, such as an anywidget's module or a render's
# PDF or HTML.
def view_policy(
    document: str, framing: Sequence[str] | None = (), *, browser: bool = False
) -> str:
    """The content security policy of a view's HTML document, which pages
    of its own origin and of the origins in `framing` may frame, or, with
    `framing` None, any page that may frame the page embedding it. `browser`
    says the notebook runs in the page."""
    directives = _view_directives(document, browser=browser)
    if framing is None:
        return "; ".join(directives)
    ancestors = " ".join(("'self'", *framing))
    return "; ".join((*directives, f"frame-ancestors {ancestors}"))


def view_meta_policy(document: str, *, browser: bool = False) -> str:
    """`view_policy` as a `<meta>` tag can carry it: without
    `frame-ancestors`, which browsers ignore there."""
    return "; ".join(_view_directives(document, browser=browser))


def _view_directives(document: str, *, browser: bool) -> tuple[str, ...]:
    sources = (
        "'self'",
        "'unsafe-eval'",
        "blob:",
        "https:",
        *(("data:",) if browser else ()),
    )
    scripts = " ".join((*sources, *script_hashes(document)))
    return (
        "default-src 'self'",
        f"script-src {scripts}",
        "style-src 'self' 'unsafe-inline' https:",
        "img-src 'self' data: blob: https:",
        "font-src 'self' data: https:",
        "media-src 'self' data: blob: https:",
        "connect-src 'self' blob: https: wss:",
        "frame-src 'self' blob:",
        "worker-src 'self' blob: https:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
    )
