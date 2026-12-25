"""HTML documents of Studio's origins and the headers they carry."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping, Sequence

from htpy import (
    Node,
    body,
    button,
    div,
    form,
    h1,
    head,
    html,
    input,
    label,
    link,
    main,
    meta,
    p,
    script,
    style,
    title,
)
from markupsafe import Markup

from marimo_studio._delivery.pages.html import HEADERS_ATTRIBUTE, NO_HEADERS
from marimo_studio._delivery.pages.policy import script_hashes, view_policy
from marimo_studio._host.capability import Send

Headers = list[tuple[bytes, bytes]]

_COMMON: Headers = [
    (b"content-type", b"text/html; charset=utf-8"),
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
]


# The pages Studio writes itself, such as the launch page that turns a key
# into a session, admit nothing beyond their own inline scripts and style and
# their origin. On a view origin the shell may frame them, so a preview frame
# shows a launch or a failed build.


_STYLE = (
    ":root{color-scheme:light dark;font:16px/1.5 system-ui,sans-serif;"
    "color:light-dark(#1f2328,#e6e6e6);background:light-dark(#fff,#151515)}"
    "body{margin:0}"
    "main{max-width:28rem;margin:12vh auto 0;padding:0 1rem}"
    "h1{margin:0 0 .5rem;font-size:1.25rem;font-weight:600;line-height:1.3}"
    "p{margin:.5rem 0;color:light-dark(#59636e,#a3a3a3)}"
    "form{display:flex;flex-wrap:wrap;gap:.5rem;margin-top:1.25rem}"
    "label{flex-basis:100%;font-size:.875rem;font-weight:500}"
    "input,button{font:inherit;padding:.375rem .75rem;border-radius:6px}"
    "input{flex:1;min-width:0;border:1px solid light-dark(#d1d9e0,#3d3d3d);"
    "background:transparent;color:inherit}"
    "button{border:0;background:light-dark(#1f2328,#e6e6e6);"
    "color:light-dark(#fff,#151515);cursor:pointer}"
)
_STYLE_SOURCE = (
    f"'sha256-{base64.b64encode(hashlib.sha256(_STYLE.encode()).digest()).decode()}'"
)


def _ancestors(ancestors: str | None) -> tuple[str, ...]:
    """The `frame-ancestors` directive for `ancestors`, or none for None."""
    return () if ancestors is None else (f"frame-ancestors {ancestors}",)


def _studio_policy(document: str, ancestors: str | None) -> str:
    scripts = " ".join(script_hashes(document)) or "'none'"
    return "; ".join(
        (
            "default-src 'none'",
            f"script-src {scripts}",
            f"style-src {_STYLE_SOURCE}",
            "connect-src 'self'",
            "base-uri 'none'",
            "form-action 'none'",
            *_ancestors(ancestors),
        )
    )


LOOPBACK = "http://127.0.0.1:* http://localhost:*"
"""The frames of a shell whose views each have a loopback origin."""


# The Studio shell admits its own scripts and styles, images it embeds,
# connections to its own origin, and the frames of `frames`: any loopback
# port at either loopback name when views get an origin each, since the
# shell frames a view created after it loaded while a document's policy is
# fixed once it loads, or its own origin when the views share it. The shell
# runs only its own scripts and frames only the links `view.launch` answers.
# Each view's page names the frames around it as its only other frame
# ancestors.
def _shell_policy(ancestors: str | None, frames: str) -> str:
    return "; ".join(
        (
            "default-src 'none'",
            "script-src 'self'",
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:",
            "font-src 'self' data:",
            "connect-src 'self'",
            f"frame-src {frames}",
            "worker-src 'self' blob:",
            "base-uri 'none'",
            "form-action 'none'",
            *_ancestors(ancestors),
        )
    )


def shell_document(
    entry: str, stylesheet: str, headers: Mapping[str, str] = NO_HEADERS
) -> str:
    """The Studio shell's document, which loads the module `entry` and
    `stylesheet`, and names the `headers` every request of the shell
    carries."""
    named = (
        {HEADERS_ATTRIBUTE: json.dumps(dict(headers), separators=(",", ":"))}
        if headers
        else {}
    )
    return str(
        html(lang="en", data_marimo_studio_state="loading", **named)[
            head[
                meta(charset="utf-8"),
                meta(name="viewport", content="width=device-width, initial-scale=1"),
                meta(name="color-scheme", content="light dark"),
                title["Marimo Studio"],
                link(rel="stylesheet", href=stylesheet),
                script(type="module", src=entry),
            ],
            body[div(id="marimo-studio-root")],
        ]
    )


def shell_headers(ancestors: str | None, frames: str) -> Headers:
    """The headers of the Studio shell's document, which the pages that
    `ancestors`, a `frame-ancestors` source list, admit may frame, or with
    None any page that may frame its embedder, and which frames the pages
    that `frames`, a `frame-src` source list, admits."""
    return [
        *_COMMON,
        (b"content-security-policy", _shell_policy(ancestors, frames).encode()),
        (b"referrer-policy", b"same-origin"),
    ]


def view_headers(
    document: str, framing: Sequence[str] | None, *, browser: bool = False
) -> Headers:
    """The headers of a view's HTML document, which pages of the origins in
    `framing` may frame, or with None any page that may frame its embedder.
    `browser` says the notebook runs in the page."""
    return [
        *_COMMON,
        (
            b"content-security-policy",
            view_policy(document, framing, browser=browser).encode(),
        ),
        (b"referrer-policy", b"same-origin"),
    ]


async def send_page(
    send: Send,
    status: int,
    document: str,
    extra: Sequence[tuple[bytes, bytes]] = (),
    *,
    ancestors: str | None,
) -> None:
    """Answer with one HTML page Studio wrote, under its strict policy.
    `ancestors` is the policy's `frame-ancestors` source list, or None for
    no framing rule of its own."""
    encoded = document.encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                *_COMMON,
                (
                    b"content-security-policy",
                    _studio_policy(document, ancestors).encode(),
                ),
                (b"referrer-policy", b"no-referrer"),
                (b"content-length", str(len(encoded)).encode()),
                *extra,
            ],
        }
    )
    await send({"type": "http.response.body", "body": encoded})


def _page(heading: str, *content: Node, state: str) -> str:
    return str(
        html(lang="en", data_marimo_studio_state=state)[
            head[
                meta(charset="utf-8"),
                meta(name="viewport", content="width=device-width, initial-scale=1"),
                meta(name="color-scheme", content="light dark"),
                title[heading],
                style[Markup(_STYLE)],
            ],
            body[main[(h1[heading], *content)]],
        ]
    )


SESSION_REQUIRED = _page(
    "Open Marimo Studio from your terminal",
    p[
        "This page needs a session. Open one of the links that ",
        "marimo-studio open printed in your terminal.",
    ],
    state="session-required",
)

NOT_FOUND = _page(
    "Not found",
    p["Marimo Studio serves no page at this address."],
    state="not-found",
)

# The launch key arrives in the fragment, which never reaches a server.
# The page removes it from the address bar and history before it sends it.
# It then opens its origin's root, `./` beside `/open`, or the view, `../<view>/`
# beside `/_studio/open`, relative to itself so a path prefix a proxy adds stays.
# A launch key opens Studio once. A browser that redeemed it keeps a session
# cookie, so the page names the address another of its tabs opens.
_LAUNCH = (
    "{const note=document.getElementById('status');"
    "const key=new URLSearchParams(location.hash.slice(1)).get('key');"
    "const view=new URLSearchParams(location.search).get('view');"
    "const target=new URL(view===null?'./':'../'+encodeURIComponent(view)+'/',"
    "location.href);"
    "history.replaceState(null,'',location.pathname+location.search);"
    "fetch(location.pathname+location.search,{method:'POST',"
    "credentials:'same-origin',cache:'no-store',"
    "headers:{'content-type':'application/json'},"
    "body:JSON.stringify({key})})"
    ".then((response)=>{if(!response.ok)throw new Error(String(response.status));"
    "location.replace(target);})"
    ".catch(()=>{note.textContent='This link was already used. Each link opens '"
    "+'Studio in one browser. To open another window there, go to '+target.href"
    "+' in that browser. For another browser, stop marimo-studio open and run it '"
    "+'again to print a new link.';});}"
)

LAUNCH = _page(
    "Opening Marimo Studio",
    p(id="status")["Opening Studio."],
    script[Markup(_LAUNCH)],
    state="launching",
)


# The password travels in a request body, never in a URL. On success the
# response sets the reader session, and the page loads again with it.
_LOGIN = (
    "{const form=document.querySelector('form');"
    "const note=document.getElementById('status');"
    "form.addEventListener('submit',(event)=>{event.preventDefault();"
    "note.textContent='Signing in.';"
    "fetch(form.getAttribute('action'),{method:'POST',"
    "credentials:'same-origin',cache:'no-store',"
    "headers:{'content-type':'application/json'},"
    "body:JSON.stringify({password:form.elements.password.value})})"
    ".then((response)=>{if(response.status===204){location.reload();return;}"
    "note.textContent=response.status===401?'That password is not right.'"
    ":response.status===429?'Too many wrong passwords. Try again in a minute.'"
    ":'Studio could not sign you in. Try again.';})"
    ".catch(()=>{note.textContent='Studio could not sign you in. Try again.';});});}"
)


def login(action: str) -> str:
    """The page that asks a reader for the password `marimo-studio serve`
    was given, and posts it to `action`, relative to the page."""
    return _page(
        "Sign in to read these views",
        form(action=action, method="post")[
            label(for_="password")["Password"],
            input(
                id="password",
                name="password",
                type="password",
                autocomplete="current-password",
                required=True,
                autofocus=True,
            ),
            button(type="submit")["Sign in"],
        ],
        p(id="status", role="status"),
        script[Markup(_LOGIN)],
        state="login",
    )


FULL = _page(
    "Every reader place is taken",
    p[
        "These views run a notebook for each reader, and every place is in ",
        "use. Try again in a few minutes.",
    ],
    state="full",
)


def unpublished(view: str, code: str, message: str, hint: str) -> str:
    """The page of a view whose startup build failed."""
    return _page(
        f"{view} has no published page",
        p(data_marimo_studio_error=code)[message],
        hint and p[hint],
        state="error",
    )
