# Upstream host

`marimo_studio._upstream` is how Studio reaches a marimo host: one connection
per host, a search of the running hosts, managed hosts, and reader hosts for
`serve`. The gateway uses the protocol connection in `_upstream/port.py`. Each
capability owns the extra operations it needs. The adapters use the host
client supplied by
[marimo-export](https://github.com/marimo-team/marimo-export),
`marimo_export.host`, from the release that [Upstream
relationship](../upstream.md#the-marimo-export-pin) describes.

## Ports

| Port              | Contract                                                                                                                                                                                                                                                             |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `UpstreamHost`    | One connection. `forward` carries a request and returns any reply. `events` opens a stream that delivers the snapshot up to `ready`, then live frames. `catalog`, `notebook`, `resolve`, `start_runtime`, `run`, `execute`, and `follow_run` wrap stable operations. |
| `ReaderNotebooks` | `start` and `claim` a host for one reader. Raises `Full` when every place is taken                                                                                                                                                                                   |

An `UpstreamHost` never reconnects. It raises `Rejected` for a problem below
500, and `Unreachable`, `TimedOut`, or `Closed` otherwise. These come from
`_host/errors.py`, carry no HTTP status, and become HTTP problems only in
`_gateway/problems.py`. A stream is an async context manager, so the caller
that enters it owns it. `Frame.raw` keeps the bytes as received, so the relay
forwards untouched frames verbatim.

`MarimoHost` bounds each attempt of a call by `CALL_TIMEOUT` (30 seconds for the
answer to start and 30 between chunks) and each stream by `STREAM_SILENCE` (45 seconds
without a byte). marimo writes a `: ping` comment after 15 seconds without an
event, so a silent stream means the host is gone and ends with `TimedOut`.
The host client allows `READ_DEADLINE` (300 seconds) so a value read can
queue behind cell runs.

A request that carries an `Idempotency-Key` repeats with the same key after a
`503` answer or an attempt that times out, until `READ_DEADLINE` has passed. The
delay starts at `RETRY_DELAY` and doubles up to `RETRY_DELAY_LIMIT`, or follows a
`Retry-After` header in seconds. This covers Studio's own calls and the requests
the gateway forwards for pages, so a host that is still preparing a runtime needs
no client of its own to retry.

## Credentials

A discovered host supplies a bearer token for `/api/marimo/v1`. A source
can attach by host and notebook ID even when the notebook has no file,
source code, or running kernel. The attachment owns its connection. The
process that started the host owns the runtime and the host process.

A managed marimo host also supplies an editor access token. The composition
root uses `HostClient.editor_access` to install editor capabilities.
`ClientFiles` implements the media capability's `NotebookFiles` port for
`/@file/` and `/public/`. Widget emulation uses the editor's kernel routes.

## Adapters

| Adapter       | File                        | Behavior                                                                                                                                                                                                                                                        |
| ------------- | --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MarimoHost`  | `marimo.py`                 | Wraps a `HostClient`. Forwards requests and streams as bytes, sends `Marimo-Attachment-Identity` on its own streams, strips client auth, cookie, and host headers. The client refuses redirects and cookies and mints request keys with Studio's private prefix |
| `Locator`     | `discovery.py`              | Reads the catalogs of running hosts and of those a workspace names, lists their notebooks, and connects to the one host that serves a file or a `NotebookRef`                                                                                                   |
| `RuntimePool` | `process_per_reader.py`     | Holds a runtime per key: a source under `open`, a reader and then a source under `serve`. See [Reader serving](serving.md)                                                                                                                                      |
| `FakeHost`    | `tests/upstream/support.py` | Scripts the `host` record, operations, and frames, and records forwards. Tests only                                                                                                                                                                             |

`attach` in `_attach.py` searches the running hosts before it starts one that
serves the author's notebook in place. A folder always gets a host of its own.
`Launch` in `_upstream/port.py` holds how Studio starts marimo: the CLI's
`--marimo` option split as a shell string, the arguments after `--` for
`marimo edit`, the environment, and the hosts the workspace names. A
`NotebookRef` (`_host/notebooks.py`) names a notebook by its host's ID of it,
and never starts a host. `attach`
refuses one its host lists at a file that exists on this machine and is not the
caller's, and trusts the ID when the path is unknown here.

### Discovery records

`hosts_directory` from `marimo_export.host` resolves the `hosts-v1` directory
under `$XDG_STATE_HOME/marimo`, `~/.local/state/marimo`, or `~/.marimo` off
POSIX. `discover_hosts` trusts a record only when its directory and file belong
to the user with no group or other permission bits, it opens without following
symlinks, stays under 64 KiB, matches the schema, names a loopback URL, and
names a live process whose start time matches. `Locator` probes
the trusted records that may serve a wanted notebook concurrently within five
seconds (`PROBE_TIMEOUT`) and skips a host whose catalog fails to decode with
the generated protocol models. Once every wanted notebook has a host, the others
have one more second (`PROBE_GRACE`). A path several
hosts serve raises `SelectionError` with their IDs. Every search passes over Studio's own gateways, whose records are named `GATEWAY_NAME`, because
each relays a notebook another host runs.

### Hosts a workspace names

A `hosts.NAME` table becomes a `HostAddress`. A `NotebookRef` holds that name as
its `host`, which is None for a notebook on this machine, so a person writes such a
notebook's ID as `marimo pair list` prints it. A `Found` notebook carries the same
open connection either way.
`configured.py` reads the token as it connects and lets marimo-export's
`HostClient` decide which addresses it reaches. `Locator` leaves these hosts out of
a search by file, and lists their notebooks without a path, since a path there
names a file on another machine.

`refusal` words why such a host did not answer. `Listing` holds that text in place
of the host's notebooks, so `open`, `notebook results`, and the shell give the
same reason. `Attachment.limits` says in one text what pages cannot
do on a host that gives Studio no editor access, whichever way it was found.

A connection keeps the token it was made with. Once a named host answers one of
its requests with `401`, `Attachment.connected` is false, the runtime pool drops
the attachment, and the next request attaches again with the token read anew.
A request makes one attempt. While the host refuses, `claim` raises
`Unauthorized`, which a page answers with its own reconnects.

### Managed hosts

`start_upstream` wraps the client from marimo-export's
[`open_host`](https://github.com/marimo-team/marimo-export) in a `MarimoHost`
with editor access. `PrivateCopy` serves a copy of the notebook's folder
instead. The launcher waits up to 60 seconds for the owned
process to publish its discovery record and serve the notebook catalog,
reporting startup failures with a redacted tail of child output. Leaving the
context closes the client, stops the process tree, and cleans up the
discovery record and any private notebook copy.

Notebook ids change when a host restarts. Studio stores notebook paths and
resolves the id on every attach.

`compose_host` attaches to every source the views read before it opens the page
origins, from `--attach`, its `attach`, or the running host that serves its
file. A source a view starts to read later attaches on its first request, and a
source whose `notebook` or `attach` changed requires the author to reopen the workspace.
Studio starts a managed host for a file no host serves, and runs cells only
there. `Assembly.lacking` names each source whose
running notebook has no results or no live runtime, and `open` warns of it.

`view export` and `serve` run a source's file on a private copy, whichever
hosts run. They read a running host only for a source `--attach` or the
configuration names there, under the
rules of [a running notebook's export](export.md#a-running-notebook). Studio
refuses a `states.<source>.yaml` that sets controls, since recording those
states would move the author's controls.

Every file starts its own `marimo edit` with the same `--marimo` command and
arguments, so `-- --sandbox` gives each source the environment its script
header declares.

## Lifecycle

`compose_host` enters the attachment on its exit stack before the development
loop and the gateway. Leaving closes those first, then the attachment's
renders, capabilities, connection, and the process Studio started. A reader host
closes when `RuntimePool` reclaims it.

`Assembly.alive` says whether the process that published the default
notebook's discovery record runs, by `process_liveness`, the check
`RuntimePool` makes for reader hosts. `open` asks every 0.25 seconds. Once the
process exited, `open` leaves the composition, which reaps the process it
started and removes both discovery records, and exits with `host-stopped`. It
does not restart the host: the marimo host owns the notebook's runtime and
session, and a new one would draw a new token, notebook ID, and runtime that
pages and agents attached to the old host cannot follow.

## Extend

A new adapter implements `UpstreamHost` and runs `UpstreamHostContract` from
`tests/upstream/support.py`: subclass it in a test module and provide the
`notebook` and `upstream` fixtures. Choose between
adapters in `_attach.py`. Nothing outside the composition roots and the unit
itself may name an adapter.

## Tests

| Invariant                               | Test                                                                                           |
| --------------------------------------- | ---------------------------------------------------------------------------------------------- |
| Every adapter meets the port            | `UpstreamHostContract` in `tests/upstream/test_fake_host.py` and `tests/upstream/test_live.py` |
| Keyed requests repeat with their key    | `tests/upstream/test_marimo_host.py`                                                           |
| A view reads a host the workspace names | `tests/gateway/test_configured_host_live.py`                                                   |
| A named host refuses with one reason    | `tests/upstream/test_discovery.py`, `tests/gateway/test_configured_host_live.py`               |
| A started host holds both tokens        | `tests/upstream/test_live.py`                                                                  |
| Probes pass over unreadable hosts       | `tests/upstream/test_discovery.py`                                                             |
| Attaching finds, starts, or refuses     | `tests/test_attach.py`                                                                         |
| Editor requests use the access token    | `tests/upstream/test_marimo_host.py`, `tests/upstream/test_live.py`                            |
| Frames parse and keep their bytes       | `tests/upstream/test_frames.py`                                                                |
| A silent stream times out               | `tests/upstream/test_marimo_host.py`                                                           |

Paths are relative to `packages/marimo-studio/`. Live tests run against marimo
hosts from PyPI.
