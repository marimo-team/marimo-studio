# Svelte starter instructions

Follow the `marimo-studio` skill for notebook ownership, projection selection,
view lifecycle, and validation. This file covers the Svelte project supplied by
this starter.

## Project intent

Build a focused athlete explorer for analysts and curious readers. Use Svelte
with Mosaic and vgplot as the primary visualization system. Seed browser DuckDB
from the projected `athlete_facts` Arrow data, then keep filters and crossfilter
selections local to the page. Label medal counts as athlete medal awards. Use an
Athlete Logbook aesthetic from `DESIGN.md`: warm linen, flat white analytical
surfaces, sharp corners, and one Strava-orange signal.

## Use the supplied Studio integration

`src/App.svelte` observes `athlete_facts` as an Arrow table.
`src/lib/athlete-explorer.ts` loads that stream into DuckDB-WASM and owns the
Mosaic controls, crossfilter, plots, scorecards, and roster table.

- `src/app.d.ts` adds Studio attributes to Svelte's element types.
- `src/page-api.d.ts` declares the parts of the `marimo-studio` page API this
  project uses. Add a declaration from the
  [page API reference](https://marimo-team.github.io/marimo-studio/reference/page-api)
  before using another part.
- `src/lib/notebook-value.ts` follows a notebook value as a Svelte store of its
  `status`, `value`, `freshness`, and `error`. Keep a `mo-value` host in the
  markup for each value, so Studio can inspect and authorize its selector. The
  host and the store share one read.

```svelte
<script lang="ts">
  import type { MarimoTable } from "marimo-studio";

  import { notebookValue } from "./lib/notebook-value.ts";

  type Row = { id: string; label: string };

  const rows = notebookValue<MarimoTable<Row>>("rows");
</script>

<span id="rows-data" hidden mo-value="rows"></span>

<output data-marimo-lens-inputs="rows-data">{$rows.value?.numRows ?? 0}</output>
```

Use the supplied declarations as the type contract. Keep page-specific value
handling in the component that consumes it.

Eager dataframes arrive as a shared `MarimoTable` backed by Flechette. Use
[https://github.com/uwdata/flechette](https://github.com/uwdata/flechette) as
the table API reference. Read a column with `getChild()`, and call `toArray()`
when a component needs row objects.

Treat the table as immutable. `table[DATA_SOURCE]`, with `DATA_SOURCE` from
`marimo-studio`, holds the Arrow IPC bytes DuckDB loads. Copy the bytes before
mutating them.

## Add dependencies

Run Deno's package manager from the view root. Use `--package-json` so Vite
resolves application dependencies through `package.json` and the installed
`node_modules` tree:

```console
deno add --package-json --frozen=false --save-exact \
  npm:d3@7 \
  npm:@observablehq/plot@0.6 \
  npm:arquero@8 \
  jsr:@std/csv@1
```

Import the package names or explicit alias written to `package.json`:

```ts
import * as d3 from "d3";
import * as Plot from "@observablehq/plot";
import * as aq from "arquero";
import { parse as parseCsv } from "@std/csv";
```

Choose the packages the page actually needs. D3 and Observable Plot render
visualizations, Arquero transforms tabular data, and `@std/csv` parses CSV
through JSR. Deno also accepts registry package subpaths and explicit local
aliases when a package's documentation calls for them.

Keep `minimumDependencyAge` and the frozen lockfile policy intact. Commit
`package.json` and `deno.lock` after adding or changing an application
dependency. Use `--frozen=false` for that intentional update. Normal builds
remain frozen.

## Work within the Svelte project

- Use Svelte 5 runes such as `$state` and `$derived` for local browser state.
- Keep the application entry in `src/main.ts` and compose the page from
  `src/App.svelte` or focused components under `src/`.
- Keep page styles in `src/style.css` or component-owned `<style>` blocks.
- Put static files under `public/` and reference them from the page. Vite copies
  that directory into the built artifact.
- Use the versions pinned by `package.json`, `deno.json`, and `deno.lock`.
  TypeScript source imports may retain their `.ts` suffix.

Studio's Svelte build runs `svelte-check` before Vite. Treat that build as the
acceptance boundary for actions, runes, imports, and packaged assets.

## Visual direction

Keep the presentation calm and focused on the data. Use the current view CSS
as the visual baseline: restrained headings, readable labels, neutral surfaces,
fine borders, and color for selection or analytical meaning. Preserve the
view's distinct audience and interaction model. Check phone, tablet, desktop,
and short landscape layouts, including populated controls and long values.
