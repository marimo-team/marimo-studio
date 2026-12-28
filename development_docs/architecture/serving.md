# Reader serving

`marimo-studio serve NOTEBOOK` serves a workspace's views to readers on one
address. Each reader gets marimo hosts of their own, so their controls and
results stay theirs, and no reader can edit or save a notebook.

```sh
notebook=analysis.py          # Each reader gets a private copy
password_file=../readers.txt  # Shared password outside the project

marimo-studio serve "$notebook" \
  --token-password-file "$password_file"
```

`--host` and `--port` choose the listening address, `0` lets the operating
system pick the port, and `--json` prints it. `--origin` names the address
readers open behind a reverse proxy, and `--base-url` the path prefix the
proxy keeps. `--max-readers` (default 4) and `--idle-timeout` (default 600
seconds) bound the reader processes.

## Composition

`compose_readers` in `_composition.py` refuses a wildcard address without
`--origin` and a notebook whose host is `browser`, builds each view for
production unless its publication is current, then assembles
`RuntimePool` and `ServingGateway`. Reader hosts get a private
`XDG_STATE_HOME`, so their discovery records stay out of the user's. Serving
publishes no discovery record of its own.

## Delivery

`delivery` decides how readers get a source. The default, `private`, gives each
reader a copy, which needs the notebook's file, so `--attach` for one is a
`ConfigurationError`.

`compose_readers` records a source with `delivery = "recorded"` once under each
view's grant, before it admits readers. A file runs on a private copy. A
notebook `--attach` names is recorded in the state it has, and Studio runs
nothing there. `SharedRecordings` holds the folders, keyed by view and source, in a
private temporary folder. Their files require a reader session.

`RuntimePool` keys readers, and each reader holds a second pool that
`_notebooks` keys by source. A request claims both, so a kernel ends at its own
idle timeout while its reader keeps others. Page HTML and shared recordings
claim no kernel. A page's stream holds the kernels its renders read, and none
on a page without live renders. A reader's first page starts the sources every
view reads.

## Reader hosts

`RuntimePool` in `_upstream/process_per_reader.py` implements the
`ReaderNotebooks` port. The composition attaches each reader to a host of
their own on a private copy of the notebook's folder. Cells read the same
files through the same relative paths, and writes to copied files stay with
that reader. Relative paths through `..` reach the reader's private temporary
directory. Absolute paths and links can reach outside the copy.

The copy starts with fresh marimo session state and cell caches. Studio
excludes view `.artifacts/` and catalog `.locks/` and `.owners/`.
The launcher skips generated caches, version-control directories, and
`node_modules/`, and links Python and Conda environments so the
`--marimo` command can find them.

Before it opens the listening socket, `check_launch` in `_attach.py` checks
that the `--marimo` command exists and how many bytes the temporary filesystem
must write. Filesystem clones consume none of the budget. `--max-copy-size`
defaults to 1000 MB. The launcher checks the same limit while preparing each
reader's copy, so files added after startup count against the budget.

`start` gives a reader a host when they open a view, and `claim` holds it
for one API request. When every place is taken, a new reader evicts the host
idle longest, or `Full` answers `503` with `Retry-After: 60`. A host with no
page of its reader open for `--idle-timeout` seconds is reclaimed.

## Gateway

`ServingGateway` in `_gateway/serving.py` serves the view pages and each
reader's view surface through `ViewOrigin` with an operation set that
excludes `edit` and `execute`. Readers sign in once at `/_studio/login` with the password
from `--token-password-file`. An address that sends `LOGIN_ATTEMPTS` (10)
wrong passwords within `LOGIN_WINDOW` (60 s) gets `429 too-many-attempts`
with `Retry-After` until the oldest of them is that old. The reader cookie is
signed, `HttpOnly`, `SameSite=Lax`, scoped to the base path, and `Secure`
behind an `https` origin. `--no-token` issues a session on the first navigation. `GET /health`
answers before host and origin checks so a proxy can probe it. The gateway
reads no forwarded headers: `--origin` and `--base-url` are the only proxy
configuration.

## Tests

| Invariant                                            | Test in `packages/marimo-studio/tests/`                                   |
| ---------------------------------------------------- | ------------------------------------------------------------------------- |
| The longest idle reader gives up its place           | `upstream/test_process_per_reader.py`                                     |
| A file one reader writes stays in their copy         | `cli/test_serve.py`                                                       |
| Readers may not edit or save, proxies are admitted   | `gateway/test_serving.py`                                                 |
| Interrupt stops every reader process                 | `cli/test_serve.py`                                                       |
| Sign-in, per-reader controls, and states in Chromium | `apps/e2e/tests/serve-keep.spec.ts`, `apps/e2e/tests/serve-strip.spec.ts` |
