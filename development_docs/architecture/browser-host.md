# Browser host

A notebook whose workspace configuration sets `runtime = "browser"` runs in
each reader's browser. Its view pages answer their Studio API inside the
page: a worker runs the notebook in [Pyodide](https://pyodide.org/), the
Python runtime compiled to WebAssembly, and `packages/hosts/src/Browser.ts`
plays the gateway's part. `open` previews such a notebook this way, and
`export` writes a folder that does the same from static files.

## Configuration

The `browser` entry of the notebook in `data-marimo-studio-sources` names a
configuration (`packages/protocol/src/Browser.ts`, written by
`_delivery/pages/browser.py`): the notebook source as saved, the Pyodide
distribution, the marimo wheel, and the view's grant. The grant holds the
view's operations, its values by name with the source of each transform,
and the sources of its rules, which the page passes to marimo-export's
read program. `open` serves it at
`/<view>/_studio/browser/configuration.json`. An export writes it under
`_marimo-studio/browser/`. A notebook the page reads by name has its own
configuration and worker, at the same paths below `sources/NAME/`.

The page's runtime shows what the view's grant shows on every transport
([Page runtime](page-runtime.md#what-a-page-shows)). This host holds the whole
notebook, and its files carry the notebook's source.

## Worker

`Browser.layer` starts the module worker
`packages/hosts/src/internal/browser/worker.ts`, which loads Pyodide from
the configured URL, installs the marimo wheel with micropip, and imports
`worker.py`. `worker.py` drives marimo's in-browser host, which serves the
stable streams and operations, and installs the notebook's PEP 723
requirements except marimo itself. A worker that fails to start answers
every request `no-runtime` with its reason, so clients do not retry.

`packages/hosts/scripts/wheel.ts`, run by `pnpm build`, downloads
`marimo-base` from PyPI, at the version of `@marimo-team/frontend`, into `_static/browser/wheels/`,
checks it against the SHA-256 PyPI lists, and writes `marimo.json` with the
version, the wheel name, and the jsDelivr Pyodide URL for the exact
`pyodide` version that the release's frontend pins, with the
Python version and package versions of that distribution's
`pyodide-lock.json`. `export` checks a `browser` notebook's
dependencies against those versions before it builds
(`check_browser_requirements` in `_delivery/pages/browser.py`), because the
worker can install only Pyodide's own build of a package the lockfile holds.
`marimo-base` is marimo without its editor frontend, the wheel marimo's own
in-browser runtime installs.

## What the layer emulates

| Need        | Module in `packages/hosts/src/internal/browser/` | Behavior                                                                                                                                                                                                                                               |
| ----------- | ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Grants      | `access.ts`                                      | Narrows `operations` and refuses with `unsupported-operation`, then `forbidden`, as the gateway does. Resolves a value name through the grant's `values` as the gateway's `Values.resolve` does                                                        |
| Value reads | `values.ts`                                      | Runs marimo-export's read program from `@marimo-team/marimo-export/internal/read-program` through `runtime.execute` with the value's transform and the grant's rules, joins its slices, embeds text, and holds other bytes behind a handle in the page |
| Widgets     | `Browser.ts`, `records.ts`                       | Sends control and model updates as worker kernel commands, keeps receipts for 300 seconds, and rewrites widget notifications to `studio.widget-message`                                                                                                |
| Streams     | `channel.ts`, `messages.ts`                      | Carries requests and events between page and worker. `../edge.ts` writes each stream as server-sent events with a heartbeat every 15 seconds                                                                                                           |

Renders need the gateway, so every render element on a browser-host page
reports `render-results-unavailable`.

## Value reads

A read names a value, and `access.ts` resolves the name as the gateway does:
a name the grant's `values` hold reads that value, an element's name of one, such
as `order-counts@display`, reads it in `sharedTypes` of the host's media
types, which for a value with `fixed_accept` keeps the host's types the value
also lists, in the host's order, matched by equality, and with `any_value`
any other selector reads its
variable at its pointer. Every other name answers `forbidden`. A value with
`fixed_accept` answers `not-acceptable` with its types in `available` when the
request asks for none. `values.ts` passes the value's
transform and the grant's `rules` to `buildReadCode(request, { transform,
rules })`, so the read program in Pyodide applies the transform after the
pointer and represents the result with the view's rules ahead of the
defaults, as the gateway's reader does. `readFailure` in `problems.ts`
answers a failure envelope of the read program with the problem the gateway
answers for it, by the table in
`protocols/studio/values/conformance/cases/read-problems.json`: a
conversion that finds no representation is `406 not-acceptable` with its
`path`, `value_type`, `accept`, `available`, and `fix`, and a value past the
read limit is `413 too-large`. A run that writes console text and no
answer, such as a traceback raised before the program answers, is
`500 read-failed` with that text in `detail`. The program answers in slices of one value
revision. A slice whose variable changed reads the value again from its
start, and a slice of the same revision whose media type, size, or SHA-256
differs answers `409 nondeterministic` that names the transform, rules, or
representation. A slice that does not decode as base64 answers
`500 internal`. Like the gateway, it embeds text up to 1,000,000 bytes, by
marimo-export's `isTextMediaType`, and holds every other answer behind a
handle. Run keys and read nonces come from the `SecureRandom` the page
provides, and `Browser.layer` checks each value's SHA-256 with
`Digest.layerWebCrypto`.

## Tests

| Invariant                                         | Test                                                                                  |
| ------------------------------------------------- | ------------------------------------------------------------------------------------- |
| The layer meets the `Notebook` contract           | `packages/notebook/tests/Browser.test.ts` over `packages/hosts/src/testing/Worker.ts` |
| Grant narrowing and widget messages               | `packages/hosts/tests/Browser.test.ts`                                                |
| Value names and accept intersections              | `packages/hosts/tests/access.test.ts`                                                 |
| Transforms, rules, and fixed accept lists         | `packages/hosts/tests/Browser.test.ts`                                                |
| Read problems and nondeterministic slices         | `packages/hosts/tests/Browser.test.ts`                                                |
| Configuration and exported files                  | `packages/marimo-studio/tests/delivery/test_browser.py`                               |
| Outputs, values, controls, and `run()` in Pyodide | `apps/e2e/tests/in-browser.spec.ts`                                                   |
