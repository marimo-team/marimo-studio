# Reader serving

`marimo-studio serve NOTEBOOK` serves a notebook's views to readers on one
address. Each reader gets a marimo host of their own, so their controls and
results stay theirs, and no reader can edit or save the notebook.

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

## Sites

`compose_readers` builds the site pages and records each shared source
under each page's grant. It runs the notebook once and closes that host
before admitting readers. Each recording lives under the private state
directory, keyed by page and source. Its files require a reader session.

`SiteReaders` holds a reader slot while a request uses a live source.
Inside that slot, a second `RuntimePool` keys private hosts by source name.
Navigation preserves each kernel until its own idle timeout. Page HTML,
shared recordings and page revision streams acquire no kernel.

## Reader hosts

`RuntimePool` in `_upstream/process_per_reader.py` implements the
`ReaderNotebooks` port. The composition starts each reader's host with marimo-export's
`open_host` on a private copy of the notebook's folder. Cells read the
same files through the same relative paths, and writes to copied files
stay with that reader. Relative paths through `..` reach the reader's
private temporary directory. Absolute paths and links can reach outside
the copy.

The copy starts with fresh marimo session state and cell caches. Studio
excludes view `.artifacts/` and catalog `.locks/` and `.owners/`.
The launcher skips generated caches, version-control directories, and
`node_modules/`, and links Python and Conda environments so the
`--marimo` command can find them.

Before it opens the listening socket, Studio calls `measure_copy` to check
how many bytes the temporary filesystem must write. Filesystem clones
consume none of the budget. `--max-copy-size` defaults to 1000 MB. The
launcher checks the same limit while preparing each reader's copy, so
files added after startup count against the budget.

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
