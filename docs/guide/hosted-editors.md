---
title: Use Studio behind a proxy
description: Run Studio inside marimo's editor when the browser reaches marimo through a reverse proxy, a path prefix, a forwarded port, or a hosted notebook service.
---

# Use Studio behind a proxy

Studio works in marimo's editor when the browser reaches marimo through a
reverse proxy, a path prefix, a forwarded port, or a hosted notebook service.
Studio then serves its panel, the Studio shell, and every view on the
editor's own address, below `_studio/`, so the proxy forwards one address.

Start marimo with Studio installed, listening where the proxy reaches it:

```sh
# uvx              Run the marimo editor
# --with           Load the Studio panel
# --host           Address the proxy connects to
# --base-url       Path prefix the proxy keeps
# --allow-origins  Public address, without the path

uvx --from "marimo>=0.26.0" \
  --with marimo-studio \
  marimo edit analysis.py \
  --headless \
  --host 0.0.0.0 \
  --base-url /notebooks/analysis \
  --allow-origins https://notebooks.example.com
```

marimo refuses the WebSocket between the editor and its kernel from a public
address that `--allow-origins` does not name.

Then publish `/notebooks/analysis/` through the proxy. In
[Caddy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy),
a web server that forwards requests, streams server-sent events, and
upgrades WebSockets by default:

```text
notebooks.example.com {
  handle /notebooks/analysis/* {
    reverse_proxy 127.0.0.1:2718
  }
}
```

Open `https://notebooks.example.com/notebooks/analysis/` and click
the Studio icon on the right edge. Everything in
[Work in the Studio shell](work-in-studio.md) works the same way.

## Where Studio serves its pages {#layouts}

Studio chooses one of two layouts when marimo's server starts:

| marimo serves the editor                                         | Studio serves its pages on                                      |
| ---------------------------------------------------------------- | --------------------------------------------------------------- |
| At `localhost` or `127.0.0.1`, with no `--base-url`              | Loopback origins of its own, one per view and one for the shell |
| At any other `--host`, below a `--base-url`, or behind `--proxy` | The editor's origin, below `_studio/`                           |

When marimo listens on loopback and the browser reaches it from elsewhere, tell
marimo so. Give it the public address of a forwarded port, such as a
[Codespaces port](https://docs.github.com/en/codespaces/developing-in-a-codespace/forwarding-ports-in-your-codespace),
with `--proxy` and `--allow-origins`:

```sh
marimo edit analysis.py \
  --proxy https://name-2718.app.github.dev \
  --allow-origins https://name-2718.app.github.dev
```

An [SSH tunnel](https://www.ssh.com/academy/ssh/tunneling-example) ends at
`localhost` in the browser too, so give marimo a path prefix instead, and open
`http://localhost:2718/analysis/`:

```sh
marimo edit analysis.py --base-url /analysis
```

::: warning Views share the editor's origin
On the editor's origin, a script on a view's page can do anything marimo's
editor page can do: read and change every view, run code in the notebook's
kernel, and call marimo's own routes. Each view's
[grant](../concepts/grants-and-capabilities.md) still narrows the API that
Studio's page runtime calls, which stops a page from calling an operation by
mistake, but it is no boundary against page code. Build views only from code
and libraries you trust as much as the notebook. On your own machine, the
loopback layout gives each view an origin of its own.

Studio's pages on the editor's origin show wherever the editor's page shows:
any page that can frame marimo's editor can frame the Studio panel inside
it. To restrict framing, apply the rule to the editor's origin at the proxy,
and it covers Studio's pages too.
:::

## Authentication

marimo's own authentication guards every Studio request below `_studio/`:
Studio answers only requests that marimo admitted to the editor, with its
access token, a session cookie, or, under `--no-token`, every request.
Run `--no-token` only behind a proxy that authenticates people itself.

Studio's links carry a path token in place of a cookie, so a proxy may drop
cookies. A page on another site cannot send a request that changes state:
it cannot learn the token, and marimo requires its `Marimo-Server-Token`
header on every such request, which Studio's pages send.

With marimo's editor credential, or under `--no-token`, Studio drives
controls in Preview. A slider moved in a view reruns the cells that read it,
in the editor's kernel.

## What the proxy forwards

| Traffic               | Requirement                                                                                                                                       |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| The path prefix       | Strip it and omit `--base-url`, or keep it and pass the same `--base-url` to marimo                                                               |
| Server-sent events    | Stream responses as they arrive. In [nginx](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_buffering), set `proxy_buffering off` |
| WebSockets            | Upgrade them, since marimo's editor reaches its kernel over a WebSocket                                                                           |
| `Marimo-Server-Token` | Forward the request header unchanged                                                                                                              |
| `Origin` and `Host`   | Forward them and name the public address in `--allow-origins`, or rewrite both to marimo's own address                                            |

Studio writes every URL relative to the page that holds it, so a prefix the
proxy strips works as well as one marimo knows from `--base-url`.

## Example: marimohub

[marimohub](https://marimohub.docs.marimo.io/) runs `marimo edit` in a
sandbox and reaches it on a per-session subdomain or below
`/proxy/<token>/` on the hub's own address. Both shapes use the editor's
origin. See [Use Studio in marimohub](marimohub.md).
