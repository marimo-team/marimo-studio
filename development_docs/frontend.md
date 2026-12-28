# Frontend workflow

Studio's browser code is a pnpm workspace of [Effect](https://effect.website/)
TypeScript packages. [Vite Plus](https://viteplus.dev/guide) (`vp`) formats,
lints, type-checks, tests, and builds them. The `pnpm-workspace.yaml` catalog
pins `effect` and its `@effect/*` packages exactly, and an override puts
marimo's `@marimo-team/host-protocol` on the same `effect`, so the
protocol's schemas and Studio's are the same values.

## Effect language service

TypeScript 7 checks the workspace, and
[`@effect/tsgo`](https://github.com/Effect-TS/tsgo) adds the Effect language
service to it: Effect-specific diagnostics, quick fixes, and hovers. The
`@effect/language-service` plugin in the root `tsconfig.json` sets which
diagnostics are errors. `pnpm lint` and `pnpm typecheck` run vite-plus through
`effect-tsgo`, so its type checks report them. To see every diagnostic for one
file, including the ones the policy leaves off:

```sh
project="$PWD/tsconfig.json"                # Workspace settings
file="$PWD/packages/notebook/src/State.ts"  # File to check

pnpm exec effect-tsgo diagnostics \
  --project "$project" \
  --file "$file"
```

Point your editor at `node_modules/.bin/effect-tsgo` as its TypeScript
language server to see the same diagnostics while you type. Tests, fakes, and
`scripts/` provide layers where they build their programs, so the plugin's
`overrides` turn `strictEffectProvide` off for them.

## Choose the owning package

| Change                                                  | Package                                            |
| ------------------------------------------------------- | -------------------------------------------------- |
| A wire shape, operation, or record                      | `packages/protocol`, then `pnpm protocol:generate` |
| Notebook state, commands, stream resume, widget port    | `packages/notebook`                                |
| How a page reaches its API: gateway, Pyodide, recording | `packages/hosts`                                   |
| How output media render                                 | `packages/outputs`                                 |
| Result hosts, the page API, readiness, page composition | `packages/presentation`                            |
| The Studio shell and the dock in marimo's editor        | `packages/studio`                                  |
| The logo, brand colors, tab icon, and social image      | `packages/brand`                                   |
| Build entries, Vite environments, emitted page types    | `apps/browser`                                     |

[Architecture](architecture.md) links the page for each area.

## Package direction

`eslint/no-restricted-imports` overrides in `vite.config.ts` enforce:

- `packages/protocol/src` imports no other workspace package, no Node module,
  no React, and no browser I/O global such as `fetch` or `window`.
- `packages/notebook`, `packages/hosts`, and `packages/outputs` never import
  `presentation` or `studio`.
- `packages/presentation` and `packages/studio` never import each other.
- Adapter modules, `@marimo-studio/hosts/*` and `@marimo-studio/outputs/*`,
  are imported only by the composition roots
  `packages/presentation/src/composition.ts` and
  `packages/studio/src/main.tsx`.
- `packages/notebook`, `packages/hosts`, `packages/outputs`,
  `packages/studio/src`, and `packages/presentation/src/*.ts` and `src/cells/`
  import none of `@effect/platform`, `@effect/schema`, `effect/unstable/*`,
  `@effect-atom/*`, `@effect-rx/*`, `jotai`, or `zod`. Effect 4 ships every
  module they use.

Workspace packages export TypeScript source, and Vite bundles it.

## Focused checks

```console
pnpm --filter @marimo-studio/notebook test
pnpm --filter @marimo-studio/presentation test
pnpm --filter @marimo-studio/studio test
pnpm test:frontend       # every package's tests
pnpm typecheck           # Python and TypeScript
pnpm lint                # formatting, oxlint with type information, architecture
```

Lint rules come from the
[`@cloudflare/oxlint-config`](https://github.com/cloudflare/oxlint-config)
preset, a shared oxlint configuration for type-safe TypeScript. The `lint`
block of `vite.config.ts` lists the preset rules the workspace keeps off, each
with its reason. A type assertion the preset reports as unsafe carries a
`SAFETY:` comment with its reason and a
`typescript/no-unsafe-type-assertion` disable directive.

Tests import from `vite-plus/test`, and Effect tests run through
[`@effect/vitest`](https://github.com/Effect-TS/effect/tree/main/packages/vitest),
Effect's Vitest integration: `it.effect` runs a scoped Effect, `layer` builds
a test's services, and `it.effect.prop` checks a property. Time moves
through Effect's `TestClock`, and tests wait on owned barriers such as
queues and deferreds. Each adapter of a port runs that port's contract kit:
`packages/notebook/src/testing/Contract.ts` for `Notebook` transports and
`packages/notebook/src/testing/Stream.ts` for resumable streams. A kit
builds the adapter's layer for each case, with an `AtomRegistry`,
`SecureRandom`, and `TestClock` beneath it.

## Build

`pnpm build` runs, in order:

1. `pnpm --filter @marimo-studio/outputs build`: marimo's output renderer
   from `@marimo-team/frontend` into `packages/outputs/dist/renderer/`.
2. `pnpm --filter @marimo-studio/browser build`: the `runtime`, `studio`,
   and `dock` Vite environments of `apps/browser/vite.config.ts`, one after
   the other, into `packages/marimo-studio/src/marimo_studio/_static/browser/`.
   Each environment has its own chunks and manifest, so the view origins, the
   Studio origin, and marimo's editor page share no chunk. Only `runtime`
   copies the renderer.
3. `pnpm --filter @marimo-studio/hosts build`: the `marimo-base` wheel of
   the same release from PyPI and `marimo.json` for the browser host into
   `_static/browser/wheels/`.
4. `node scripts/package.ts demo` copies the Coin Lab project in
   `examples/multi-notebook/` into `_static/coin-lab/` for `demo --multi-notebook`.
5. `node scripts/package.ts assets` checks the browser asset budgets.

`_static/` is generated and ignored by Git. The Python package serves `_static/browser/` at
`/_studio/assets/` on each view's origin and `/assets/` on the Studio origin.

The browser build also writes `_static/build-sources.json`, a digest of each
source file that shaped the assets. In a checkout, `open`, `serve`, and
`view export` compare those digests first and stop with `protocol-error` and
a `pnpm build` hint once a source changed, so a test run after a source edit
needs `pnpm build` first. An installed package skips the comparison.

## Asset budgets

`scripts/lib/Assets.ts` reads the Vite manifests and fails the build when a
graph exceeds its budget. A first load counts an entry's chunk and its
static imports with their stylesheets and assets. Dynamic imports load on
first use and count only toward the graphs that name them.

| Graph                                       |     Budget |      Gzip |
| ------------------------------------------- | ---------: | --------: |
| Page runtime, `runtime.js` first load       |    516 KiB |   172 KiB |
| Shell, `studio.js` first load               |    800 KiB |   240 KiB |
| Source editor beyond the shell's first load |    470 KiB |   150 KiB |
| Dock in marimo's editor, `dock.js`          |    168 KiB |    50 KiB |
| marimo output renderer first load           |  5,900 KiB | 2,400 KiB |
| marimo output renderer directory            | 20,480 KiB | 6,400 KiB |
| Browser host wheels                         |  2,560 KiB | 2,560 KiB |

The comment above `budgets` records the last measurement of each graph.
When a change raises a budget, measure first, keep the new budget about 10
percent above the measurement, and update that comment.

## Browser acceptance

`pnpm e2e` builds, then runs Playwright in Chromium (`apps/e2e`). Each worker
starts `marimo-studio open` on a fixture notebook and
reads its links from `--json`, so no port is fixed. [Tests](testing.md)
lists the specs.

For the editor dock, run `uv run --with marimo marimo edit analysis.py --headless`
after `pnpm build`. Use a scratch notebook because creating a view updates
its settings and writes a view project beside it. Open marimo's **Files** panel
and Studio's side by side, in light and dark themes, and compare their icons,
headers, borders, and dividers. Add the first view, resize the panel, drag it
shut, and reopen it to check the width and keyboard focus. See
[the editor dock](architecture/shell.md#the-dock-in-marimos-editor) for
the messages between the dock and the shell.
