# Upstream host

`marimo_studio._upstream` is how Studio reaches a marimo host: one connection
per host, locators that find or start a host, and reader hosts for `serve`.
Everything above it (the gateway, capabilities, renders, and runtime checks)
reaches marimo only through the ports in `_upstream/port.py`. Its adapters
speak HTTP through the host client of
[marimo-export](https://github.com/marimo-team/marimo-export),
`marimo_export.host`, from the release that
[Upstream relationship](../upstream.md#the-marimo-export-pin) describes.

## Ports

| Port              | Contract                                                                                                                                                                                                                                                                                                                                                             |
| ----------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `UpstreamHost`    | One connection. `forward` carries a request and returns any reply. `events` opens a stream that delivers the snapshot up to `ready`, then live frames. `catalog`, `notebook`, `resolve`, `start_runtime`, `run`, `execute`, and `follow_run` wrap stable operations. `read_output_file` and `read_public_file` read notebook resources with the editor access token. |
| `ReaderNotebooks` | `start` and `claim` a host for one reader. Raises `Full` when every place is taken                                                                                                                                                                                                                                                                                   |

An `UpstreamHost` never reconnects. It raises `Rejected` for a problem below
500, and `Unreachable`, `TimedOut`, or `Closed` otherwise. These come from
`_host/errors.py`, carry no HTTP status, and become HTTP problems only in
`_gateway/problems.py`. A stream is an async context manager, so the caller
that enters it owns it. `Frame.raw` keeps the bytes as received, so the relay
forwards untouched frames verbatim.

`MarimoHost` bounds each call by `CALL_TIMEOUT` (30 seconds for the answer to
start and 30 between chunks) and each stream by `STREAM_SILENCE` (45 seconds
without a byte). marimo writes a `: ping` comment after 15 seconds without an
event, so a silent stream means the host is gone and ends with `TimedOut`.
The host client allows `READ_DEADLINE` (300 seconds) so a value read can
queue behind cell runs.

## Credentials

`Credentials` in `_upstream/port.py` names what a connection holds:

- `BEARER`: the token from the host's discovery record. It opens the host API
  at `/api/marimo/v1` and nothing else.
- `EDITOR`: the bearer token plus the server access token. It also opens
  `/sse`, `/api/kernel/*`, and `/@file/`, which widget emulation and output
  files need. Accessing `editor` raises `Unsupported` on a `BEARER`
  connection.

## Adapters

| Adapter            | File                        | Behavior                                                                                                                                                                                                                                                                            |
| ------------------ | --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MarimoHost`       | `marimo.py`                 | Wraps a `HostClient` for a loopback host. Forwards requests and streams as bytes, sends `Marimo-Attachment-Identity` on its own streams, strips client auth, cookie, and host headers. The client refuses redirects and cookies and mints request keys with Studio's private prefix |
| `DiscoveryLocator` | `discovery.py`              | Reads `hosts-v1` records in marimo's state directory with `discover_hosts` and attaches with `BEARER` to the first live host that resolves the notebook                                                                                                                             |
| `ProcessPerReader` | `process_per_reader.py`     | One managed host per reader on a private copy of the notebook directory. See [Reader serving](serving.md)                                                                                                                                                                           |
| `FakeHost`         | `tests/upstream/support.py` | Scripts the `host` record, operations, and frames, and records forwards. Tests only                                                                                                                                                                                                 |

`open_upstream` in `_upstream/connection.py` tries discovery before starting a
host that serves the author's notebook in place. The CLI's `--marimo` option
sets the command, split as a shell string, and arguments after `--` go to
`marimo edit`.

### Discovery records

`hosts_directory` from `marimo_export.host` resolves the `hosts-v1` directory
under `$XDG_STATE_HOME/marimo`, `~/.local/state/marimo`, or `~/.marimo` off
POSIX. `discover_hosts` trusts a record only when its directory and file
belong to the user with no group or other permission bits, it opens without
following symlinks, stays under 64 KiB, matches the schema, names a loopback
URL, and names a live process whose start time matches. `DiscoveryLocator`
probes trusted records concurrently within five seconds (`PROBE_TIMEOUT`) and
skips a host whose catalog fails to decode with the generated protocol models.

### Managed hosts

`start_upstream` wraps the client from marimo-export's
[`open_host`](https://github.com/marimo-team/marimo-export) in a `MarimoHost`
with `EDITOR` credentials. The launcher waits up to 60 seconds for the owned
process to publish its discovery record and serve the notebook catalog,
reporting startup failures with a redacted tail of child output. Leaving the
context closes the client, stops the process tree, and cleans up the
discovery record and any private notebook copy.

Notebook ids change when a host restarts. Studio stores notebook paths and
resolves the id with `resolve` on every attach.

## Lifecycle

`compose_host` enters the locator's connection on the composition's exit
stack, so the upstream connection and the process behind it close after the
gateway, the development loop, renders, and capabilities. A reader host
closes when `ProcessPerReader` reclaims it.

## Extend

A new adapter implements `UpstreamHost` and runs `UpstreamHostContract` from
`tests/upstream/support.py`: subclass it in a test module and provide the
`notebook` and `upstream` fixtures. Choose a new locator in
`_upstream/connection.py`. Nothing outside `_composition.py` and the unit
itself may name an adapter.

## Tests

| Invariant                            | Test                                                                                           |
| ------------------------------------ | ---------------------------------------------------------------------------------------------- |
| Every adapter meets the port         | `UpstreamHostContract` in `tests/upstream/test_fake_host.py` and `tests/upstream/test_live.py` |
| A started host holds both tokens     | `tests/upstream/test_live.py`                                                                  |
| Probes pass over unreadable hosts    | `tests/upstream/test_discovery.py`                                                             |
| Editor requests use the access token | `tests/upstream/test_marimo_host.py`, `tests/upstream/test_live.py`                            |
| Frames parse and keep their bytes    | `tests/upstream/test_frames.py`                                                                |
| A silent stream times out            | `tests/upstream/test_marimo_host.py`                                                           |

Paths are relative to `packages/marimo-studio/`. Live tests run against hosts
of the pinned marimo release from PyPI.
