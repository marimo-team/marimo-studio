---
title: Serve views to readers
description: Serve live views with marimo-studio serve, giving each reader a dedicated marimo host behind a password and an optional reverse proxy.
---

# Serve views to readers

Run `marimo-studio serve` to serve live views to multiple readers on one
origin, giving each reader a dedicated
[marimo host](../reference/glossary.md#marimo-host) on a private copy of the
notebook's directory behind a password:

```console
marimo-studio serve analysis.py --token-password-file readers.txt \
  --marimo "uv run --no-project --with marimo==0.26.0 marimo"
```

```text
Serving the views to readers at http://127.0.0.1:58026/
  view dashboard http://127.0.0.1:58026/dashboard/
  listening 127.0.0.1:58026
  sign in the password in readers.txt
  readers at most 4, each reclaimed after 600 s without a page open
Press Ctrl+C to stop.
```

Before listening, Studio builds every view for production (or reuses current
production builds) and serves those artifacts without watching source files.
`--port` defaults to `0`, letting the operating system pick an available port.

## Reader authentication

`--token-password-file` points to a file containing one shared password
(leading and trailing whitespace is trimmed). Readers enter it once on the
**Sign in to read these views** page:

```console
printf '%s\n' 'correct horse battery staple' > readers.txt
chmod 600 readers.txt
```

Signed-in browsers hold an `HttpOnly` cookie signed with an ephemeral key drawn
at startup, so restarting `serve` signs readers out. Pass `--no-token` for
unauthenticated access instead. `serve` requires exactly one of
`--token-password-file` or `--no-token`.

## Each reader's notebook

When a reader opens a view, Studio starts `marimo edit` using `--marimo` (and
any arguments after `--`) on a private copy of the notebook's directory and
runs every cell once. Multiple tabs in the same browser share that process.

- **Isolated working copy.** The copy includes the notebook and project files
  such as `data/`. Files written inside the copy stay private to that reader
  and are deleted when their process stops.
- **Excluded and linked directories.** Each copy gets its own marimo session
  state and cell cache. Studio skips Studio build artifacts, version-control
  folders, `node_modules/`, `__pycache__/`, and directories marked by
  `CACHEDIR.TAG`. It symlinks Python environments (`pyvenv.cfg`) and Conda or
  Pixi environments (`conda-meta/`) so commands like `--marimo "uv run marimo"`
  reuse the author's environment.
- **Paths outside the directory.** Relative paths through `..` stay in the
  reader's temporary directory. Absolute paths and symlinks pointing outside
  the directory reach the shared host files.
- **Capabilities.** Views keep the `values`, `controls`, and `run`
  [capabilities](../concepts/grants-and-capabilities.md) their `view.toml`
  grants. `serve` withholds `edit` and `execute` from every reader.
- **Capacity and idle timeout.** A reader's process stops after
  `--idle-timeout` seconds (600 by default) with no page open. `--max-readers`
  (4 by default) caps concurrent processes: a new reader reclaims the
  longest-idle slot, or receives **Every reader place is taken** (`503` with
  `Retry-After: 60`) if every slot has an open page. Size `--max-readers` to
  the memory footprint of one notebook kernel.

`serve` refuses notebooks configured with `host = "browser"`. Export those
views and host the static files instead
([The notebook in the browser](export.md#the-notebook-in-the-browser)).

### Copy size budget

Studio creates reader copies under `TMPDIR`. On filesystems supporting
copy-on-write clones (APFS on macOS, Btrfs on Linux), files clone without
duplicating disk blocks until modified. Elsewhere, files copy byte for byte.

Before listening, `serve` checks the uncompressed copy size against
`--max-copy-size` (1,000 MB per reader by default) and exits if exceeded:

```text
Error: /srv/occupancy needs at least 2,400 MB copied for each reader. The limit is 1,000 MB. Raise --max-copy-size, move read-only data out of the folder, or set TMPDIR to a folder on the notebook's filesystem if it can clone files.
```

Large read-only datasets referenced by absolute path stay outside the per-reader
copy.

## Behind a reverse proxy

Keep `--host 127.0.0.1` and terminate HTTPS at a reverse proxy. Pass `--origin`
with the public scheme, host, and port so Studio accepts requests and sets
`Secure` cookies:

```console
marimo-studio serve analysis.py --origin https://notebooks.example.com \
  --token-password-file readers.txt \
  --marimo "uv run --no-project --with marimo==0.26.0 marimo"
```

Read the OS-picked `listening` address from `serve` (or `serve --json`) and
point the reverse proxy at `127.0.0.1:<port>`. Studio validates `Host` against
`--origin` (or the listening address), requires any `Origin` header to match
`--origin`, and ignores `X-Forwarded-*` headers.

Configure the reverse proxy to stream `text/event-stream` responses unbuffered
so updates reach pages immediately.

### Serve below a path prefix

Studio emits relative URLs, supporting subpaths such as `/occupancy/` in two
proxy configurations:

- **Proxy strips the prefix.** Omit `--base-url`. In
  [Caddy](https://caddyserver.com/docs/caddyfile/directives/handle_path),
  `handle_path` strips `/occupancy`:

  ```text
  notebooks.example.com {
    handle_path /occupancy/* {
      reverse_proxy 127.0.0.1:<port>
    }
  }
  ```

- **Proxy keeps the prefix.** Pass `--base-url /occupancy`:

  ```console
  marimo-studio serve analysis.py --origin https://notebooks.example.com \
    --base-url /occupancy --token-password-file readers.txt \
    --marimo "uv run --no-project --with marimo==0.26.0 marimo"
  ```

  ```text
  notebooks.example.com {
    handle /occupancy/* {
      reverse_proxy 127.0.0.1:<port>
    }
  }
  ```

In both setups, `/occupancy/` redirects readers to the notebook's default view.

## Health checks

`GET /health` (below `--base-url` when set) responds `200` with
`{"status":"healthy"}` without authentication:

```console
curl https://notebooks.example.com/occupancy/health
```

## Security

Each reader runs a live Python kernel executing your notebook. Before exposing
`serve`:

- **Terminate HTTPS in front of Studio.** Studio speaks plain HTTP. Binding
  `--host 0.0.0.0` requires `--origin`.
- **Plan for shared password throttling.** After 10 wrong passwords from one
  peer address within 60 seconds, `serve` answers `429` for up to 60 seconds.
  Because `serve` ignores forwarded headers, all readers behind one proxy share
  that rate limit. Add authentication at the reverse proxy when readers need
  individual accounts.
- **Keep shared files outside the folder read-only.** Absolute paths, external
  symlinks, and linked virtual environments point to shared host files.
- **Trust every view on the origin.** All views share the reader's session.
  A script loaded by any view, including an `https:` script, can call the
  operations granted to the other views in that session.
- **Run with least privilege.** Every reader's marimo process inherits the
  operating-system permissions of the user running `marimo-studio serve`.

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> to stop `serve`, shut down all reader
processes, and remove their temporary copies.
