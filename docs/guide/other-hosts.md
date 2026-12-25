---
title: Build views over a notebook on another host
description: Name a host by its API URL and bearer token in studio.toml, bind a site source to one of its notebooks by ID, and build pages over it.
---

# Build views over a notebook on another host

A [site](sites.md) source can read a notebook on any server that speaks
marimo's [host protocol](../concepts/host-protocol.md), addressed by its API
URL and a bearer token. The notebook needs no file on your machine and the
host needs no discovery record. [marimohub](https://github.com/marimo-team/marimohub),
a self-hosted notebook hub, is one such host: it serves the protocol at
`/api/host/v1` and gives each notebook an ID such as
`proj-vy3520knwts9dkne:nb-ts5q3espzb61mewp`.

## Name the host and the notebook

Declare the host under `[hosts.NAME]` in `studio.toml`, then point a source at
it with `host` and the host's `notebook_id`:

```toml
title = "Coin flips"
default = "flips"

[hosts.hub]
url = "https://hub.example.com/api/host/v1"
token_file = "~/.config/hub/token"

[sources.coins]
host = "hub"
notebook_id = "proj-vy3520knwts9dkne:nb-ts5q3espzb61mewp"

[pages.flips]
title = "Flips"
```

Studio reads the token from `token_file`, or from the environment variable
that `token_env` names, each time it opens the site. Keep the token file
outside the site folder. Studio refuses a `token_file` inside it, so the
token stays out of the files you commit, export, or share. The token never
appears in `studio.toml`, command output, the Studio shell, or page code.

## Find the notebook ID

List the notebooks the site's hosts serve:

```sh
marimo-studio site targets my-site
```

```text
Welcome to marimohub hub proj-vy3520knwts9dkne:nb-b02rdq7c9r38772f
Coin flips hub proj-vy3520knwts9dkne:nb-ts5q3espzb61mewp
```

Each line shows the notebook name, the host name, and the notebook ID.
Copy the ID into `notebook_id`. A host that refuses the token appears on
standard error with the reason, such as
`unauthorized Host 'hub' refused Studio's bearer token.`

You can also bind a source for one session with
`--bind NAME HOST NOTEBOOK_ID`. `HOST` is the name of a configured host or
the ID of a local host that `site targets` lists. A binding on the command
line wins over the one in `studio.toml`.

## Open the site

```sh
marimo-studio open my-site
```

Studio confirms the notebook in the host's catalog before it prints the
page links. It attaches to the notebook as the host holds it: pages show the
results of the notebook's runtime, and Studio starts nothing on the host.
Open the notebook in the host's own editor to start it, or give the page the
`run` capability and run cells from it. Set `observe = true` on the source
to keep pages from running anything.

Pages read the notebook through the [page API](../reference/page-api.md) and
`<marimo-cell>` hosts as they would for a local notebook. A page with the
`run` capability can run cells on the host. Name every cell a run needs,
since a host runs the cells a request names:

```html
<span mo-source="coins" mo-value="heads"></span>
<marimo-cell source="coins" name="chart"></marimo-cell>
<button id="flip" type="button">Flip again</button>
<script type="module">
  import { connect } from "marimo-studio";

  const notebook = await connect("coins");
  document.querySelector("#flip").addEventListener("click", () => {
    notebook.run(["controls", "flips", "chart"]).catch(console.error);
  });
</script>
```

## Answer the host's questions {#host-questions}

A host can ask a question before it starts a runtime, for example when
someone else holds the notebook's editor. A page that calls
`startRuntime()` receives it as a `decision-required` problem, with each
decision's `id` and its options.

To have Studio start the runtime with your answer, open the site with
`--decide NAME DECISION OPTION`. Studio starts the source's runtime when a
page first uses it, sends the answers, and runs every cell once. A notebook
whose runtime is already live keeps its state. The first page load waits for
the start, which can take a minute on a host that prepares a sandbox first.

```sh
marimo-studio open my-site --decide coins editor temporary
```

When the host asks a question your answers leave open, Studio prints it and
leaves the runtime stopped:

```text
The host needs a choice before it starts the runtime of source 'coins'.
  editor: Someone else is editing Coin flips. What should happen?
    takeover  Take over the editor
    temporary  Start a private copy
Reopen the site with --decide coins DECISION OPTION.
```

When the host starts the runtime under another notebook ID, such as a
private copy, the source serves that notebook for the rest of the session.

## What pages can do on the host

Each capability in `view.toml` maps to operations the host offers. Studio
grants a page the operations its `view.toml` asks for and the host allows
the token, and nothing more.

| Capability | Works on a host that                                                                                                                           |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `values`   | Serves `studio.value.read`, or offers `runtime.execute` with a runtime that reports its marimo version. Studio then reads with scratch Python. |
| `run`      | Offers `runtime.run` and the other runtime operations                                                                                          |
| `edit`     | Offers `notebook.edit` and `notebook.save`                                                                                                     |
| `execute`  | Offers `runtime.execute`                                                                                                                       |
| `controls` | Serves `studio.widget.send`                                                                                                                    |

Controls, the [Lens](lens.md) dock, and files that outputs reference under
`@file/` and `public/` use marimo's editor routes on a host that Studio
starts itself. A host reached by URL gives Studio no editor credential, so
on such a host pages show controls read-only and no Lens dock or referenced
files. Studio names what a source lacks when a page first uses it:

```text
Source 'coins': pages show no controls or output files. The host serves no operation for them and gives Studio no marimo editor credential.
```

## Addresses and timeouts

Use an `https` URL for a host on another machine, and `http` or `https` for one
on yours, such as `http://127.0.0.1:4200/api/host/v1`. Studio refuses `http` to
another machine, because the token would cross the network unencrypted. It
follows no redirect, so name the URL the API answers at.

Studio checks the host's TLS certificate. For a host behind a company proxy or
with a private certificate authority, set these environment variables before
you run Studio:

| Variable                                   | Purpose                                                 |
| ------------------------------------------ | ------------------------------------------------------- |
| `HTTPS_PROXY`, `ALL_PROXY`, and `NO_PROXY` | The proxy to use, and the hosts to reach without it     |
| `SSL_CERT_FILE` and `SSL_CERT_DIR`         | Certificate authorities to trust, as a file or a folder |

Studio ignores them for a host at `localhost` or another loopback address, an
address that stays on your machine.

Studio waits 30 seconds for each answer to start. A request that changes the
notebook and carries an `Idempotency-Key`, such as a runtime start, repeats
with the same key after a `503` or a timeout, for up to 300 seconds. A host
that answers `503` while it starts a sandbox therefore needs no action from
you.

Studio reads the token when the site opens, and `open` stops with the
host's reason when the host refuses it. When the host stops accepting the
token while the site is open, for example after you revoke it, the
**Sources** sheet in the Studio shell shows **The host refused Studio's
token**, and pages report that they lost their connection to the notebook
with the code `host-unauthorized`. Update the token, then reopen the site.

When the host stops answering, pages keep their last results, say that
they lost their connection, and pick the notebook up again once the host
answers at the same URL with the same token and notebook ID. A plain
`marimo edit` host draws a new token and new notebook IDs each time it
starts, so after it restarts, update `studio.toml` and reopen the site.

To [serve](serve.md) or [export](export.md) a site, give each source a
notebook file that Studio can run.
