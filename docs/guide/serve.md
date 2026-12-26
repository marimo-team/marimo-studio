---
title: Serve views to readers
description: Serve live views to readers, each with a private copy of the notebook, behind a password.
---

# Serve views to readers

Give each reader a private [kernel](../reference/glossary.md#kernel)
on your server. Readers can change controls and rerun cells independently.
If they only need the results you’ve already computed, [export a view](export.md).

To try the reader experience on your machine, run the command beside
`analysis.py`. For the [demo](getting-started.md), run `cd studio-demo` first.
Use [uv](https://docs.astral.sh/uv/) to run Studio and marimo together.

```sh
uvx --with "marimo>=0.26.0" marimo-studio serve analysis.py
```

Your browser opens the page. Sign in with the password in the terminal. Change a
control, then open the link in a private browser window and sign in again. The second
session starts with the original values.

Studio builds the views before it starts serving. Restart the command to
publish edits. By default the link works on your machine. Review
[security](#security) and [reverse proxy setup](#behind-a-reverse-proxy)
before giving other people access.

## Reader authentication

Readers share one password. `serve` makes a random one each time it starts and
prints it. Set your own with `--token-password`, or keep it out of the process
list with `--token-password-file`. Use a file outside the notebook folder that
only you can read, or `-` to read the password from stdin. `--no-token` lets
every reader in.

Restarting `serve` signs readers out.

## How Studio isolates readers {#each-reader-s-notebook}

When a reader opens a view, Studio copies the notebook's folder, starts marimo
there, and runs every cell once. Tabs in the same browser share that kernel.

- **Files.** What the notebook writes in its folder stays in the reader's copy,
  which is deleted when that marimo stops. The copy leaves out `.git/`,
  `node_modules/`, caches, and build files, and links to a virtual environment in
  the folder. For a large folder, see [Copy size](../reference/cli.md#copy-size).
- **Paths outside the folder.** Absolute paths and links that point outside reach
  the original files. Make those read-only.
- **Capabilities.** Pages keep the `values`, `controls`, and `run`
  [capabilities](../concepts/grants-and-capabilities.md) that `view.toml` grants.
  `serve` withholds `edit` and `execute`.
- **How many readers.** A reader's marimo stops after `--session-ttl` seconds
  (120) with no page open. `--max-readers` (4) limits how many run at once. The
  next reader takes the place that has been idle longest, or sees **Every reader
  place is taken**. Choose a number your server has memory for. A view that
  [uses other notebooks](several-notebooks.md#share-the-views) can need one
  process for each.

`serve` refuses a notebook with `runtime = "browser"`.
[Export it](export.md#the-notebook-in-the-browser) instead.

## Behind a reverse proxy

Let a reverse proxy on the same machine handle HTTPS, and give Studio the address
that readers open:

```sh
# uvx                    Run Studio with marimo
# --port                 Port the reverse proxy forwards to
# --proxy                Public site address
# --token-password-file  Reader password file

uvx --with "marimo>=0.26.0" marimo-studio serve analysis.py \
  --port 8080 \
  --proxy https://notebooks.example.com \
  --token-password-file ../readers.txt
```

Point the reverse proxy at `127.0.0.1:8080`. Studio refuses a request whose `Host`
or `Origin` is another address than `--proxy`, and ignores `X-Forwarded-*`
headers. Let the proxy pass `text/event-stream` responses on without buffering,
or updates reach pages late.

### Serve below a path prefix

To serve at a path such as `/occupancy/`, choose by what the proxy does with it:

- **Proxy strips the prefix.** Omit `--base-url`. In
  [Caddy](https://caddyserver.com/docs/caddyfile/directives/handle_path),
  `handle_path` strips `/occupancy`:

  ```text
  notebooks.example.com {
    handle_path /occupancy/* {
      reverse_proxy 127.0.0.1:8080
    }
  }
  ```

- **Proxy keeps the prefix.** Pass `--base-url /occupancy`:

  ```sh
  # --proxy     Public site address
  # --base-url  Path kept by the proxy

  uvx --with "marimo>=0.26.0" marimo-studio serve analysis.py \
    --port 8080 \
    --proxy https://notebooks.example.com \
    --base-url /occupancy \
    --token-password-file ../readers.txt
  ```

  ```text
  notebooks.example.com {
    handle /occupancy/* {
      reverse_proxy 127.0.0.1:8080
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

Each reader runs your notebook on your server. Before you share the address:

- **Use HTTPS in front of Studio.** Studio speaks plain HTTP.
- **Run `serve` as a user with few permissions.** Every reader's marimo runs with
  the permissions of that user.
- **Trust every script in every view.** All views share the reader's session, so a
  script in one view can do what any of them may do.
- **Know what a page receives.** Readers can see the names of all cells and
  variables, the results the page shows, and cell source when a view grants
  `code`. See
  [What a page receives](../concepts/grants-and-capabilities.md#what-a-page-receives).
- **Expect one limit for wrong passwords.** After 10 within 60 seconds from one
  address, `serve` answers `429` for up to 60 seconds. Readers behind one proxy
  count as one address. For accounts, let the proxy ask who they are.

Press <kbd>Ctrl</kbd>+<kbd>C</kbd> to stop `serve`, shut down all reader
processes, and remove their temporary copies.
