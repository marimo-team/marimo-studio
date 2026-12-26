---
title: Use a notebook on another server
description: Name a notebook server such as marimohub by its address and token, and show results of its notebooks in a view.
---

# Use a notebook on another server

A view can show results of a notebook that runs on another server, such as
[marimohub](https://github.com/marimo-team/marimohub), beside or in place of one
on your machine. You need the address of the server's
[host protocol](../concepts/host-protocol.md) API and a token. The notebook
needs no file on your machine.

## Name the server and the notebook

Add the server under `hosts`, and give the notebook a name under `sources`. In a
notebook's script header:

```python
# /// script
# [tool.marimo-studio]
# default = "dashboard"
#
# [tool.marimo-studio.hosts.hub]
# url = "https://hub.example.com/api/host/v1"
# token_file = "~/.config/hub/token"
#
# [tool.marimo-studio.sources.coins]
# attach = "hub/proj-vy3520knwts9dkne:nb-ts5q3espzb61mewp"
# ///
```

`pyproject.toml` takes the same tables, and a `studio.toml` takes them as
`[hosts.hub]` and `[sources.coins]`.

`attach` is the name of the server, a slash, and the server's ID of the
notebook. **Add notebook** in Studio's **Results** lists the notebooks the token
can read and writes the `sources` table for you. When the server has no notebook
with the ID you wrote, `open` lists those it has.

## Keep the token out of the project

Studio reads the token from the file `token_file` names, or from the environment
variable `token_env` names, each time it connects. Keep the file outside the
project's folder. Studio refuses one inside it, so the token stays out of what
you commit, export, or share. Pages never receive it.

## Show its results

Grant the notebook in `view.toml` and write its name in front of a result, as for
[any other notebook](several-notebooks.md):

```toml
[sources.coins]
capabilities = ["values"]
```

```html
<span mo-value="coins:heads"></span> <marimo-cell name="coins:chart"></marimo-cell>
```

`open`, `validate`, `serve`, and `view export` then read the notebook where it
runs. `serve` needs `delivery = "recorded"` for it, since a reader's private copy
needs a file. `--attach coins=hub/NOTEBOOK_ID` reads another notebook under that
name for one command.

## Run it

Run the notebook on its server, in its own editor. **Open in marimo**, in
**Results** and over a preview without results, opens it in your browser when the
server offers that. The server asks you to sign in as it always does. Pages show
the results the notebook has, saved ones included, and follow it while it runs.
Studio starts and runs nothing there.

`attach` always reads the notebook whose ID it holds. When a server gives you a
private copy to run, the copy is another notebook with an ID of its own, and
your pages go on showing the original. To show the copy, put its ID in `attach`,
or pass it for one command with `--attach`.

## What pages can do there

A page may do what its `view.toml` grants and the server allows the token. A
server gives Studio no access as marimo's editor, so unless it offers calls for
them, controls are read-only and files that outputs link to are missing. `open`
says so once for each notebook, and **Results** shows it beside the notebook:

```text
coins: Pages cannot change controls or show files that outputs link to. The host offers Studio no operation for it and no access as marimo's editor.
```

To work with controls, open Studio inside marimo's editor
[on the server](hosted-editors.md).

## Addresses

Use `https` for a server on another machine, and `http` or `https` for one on
yours, such as `http://127.0.0.1:4200/api/host/v1`. Studio refuses `http` to
another machine, because the token would cross the network unencrypted. It follows
no redirect, so name the address the API answers at.

Studio checks the server's certificate. For a server behind a company proxy or
with a private certificate authority, set these environment variables before you
run Studio:

| Variable                                   | Purpose                                                 |
| ------------------------------------------ | ------------------------------------------------------- |
| `HTTPS_PROXY`, `ALL_PROXY`, and `NO_PROXY` | The proxy to use, and the servers to reach without it   |
| `SSL_CERT_FILE` and `SSL_CERT_DIR`         | Certificate authorities to trust, as a file or a folder |

They do not apply to `localhost` and other addresses that stay on your machine.

When a server refuses the token or does not answer, `open` stops with the reason,
and **Results** and **Add notebook** show the same one. While Studio is open, it
reads the token file again after the server refused the old token, so an updated
file needs no other change. A variable that `token_env` names stays as it was
when Studio started, so open Studio again after you change it.
