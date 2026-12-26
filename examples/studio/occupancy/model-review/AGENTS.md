# React starter instructions

Follow the `marimo-studio` skill for notebook ownership, projection selection,
view lifecycle, and validation. This file covers the React project supplied by
this starter.

## Project intent

Build a concise model-review page for analysts and facilities managers. Use
Recharts for the threshold curve, mount the native `analysis_scope_control`
cell, and consume the notebook-owned `occupancy_analysis` snapshot. The
snapshot contains the complete finite threshold sweep for the selected scope.
Keep threshold selection in React so changing the operating point selects
notebook-computed evidence immediately. Keep the page readable as a printable
review artifact. Follow the Parchment Evidence Ledger in `DESIGN.md`, and label
the threshold metrics as in-sample training evidence.

## Use the supplied Studio integration

`src/App.tsx` mounts `analysis_scope_control`, observes `occupancy_analysis`,
and selects a threshold from its `model.evidence` rows. React owns the scope
readout, threshold control, threshold chart, confusion counts, and
error-evidence table.

- `src/marimo-studio.d.ts` types the Studio custom elements and attributes for
  React. Keep the reference at the top of `src/App.tsx`. Extend application
  types in a separate declaration when the page introduces its own elements.
- `src/page-api.d.ts` declares the parts of the `marimo-studio` page API this
  project uses. Add a declaration from the
  [page API reference](https://marimo-team.github.io/marimo-studio/reference/page-api)
  before using another part.
- `src/lib/use-notebook-value.ts` follows a notebook value as React state: its
  `status`, `value`, `freshness`, and `error`. Keep a `mo-value` host in JSX for
  each value, so Studio can inspect and authorize its selector. The host and the
  hook share one read.

```tsx
import type { MarimoTable } from "marimo-studio";

import { useNotebookValue } from "./lib/use-notebook-value.ts";

type Row = { id: string; label: string };

const { value: rows } = useNotebookValue<MarimoTable<Row>>("rows");

return (
  <>
    <span hidden mo-value="rows" />
    <output>{rows?.numRows ?? 0}</output>
  </>
);
```

Use the supplied declarations as the type contract. A custom-element type error
indicates a missing declaration reference or an invalid attribute.

Eager dataframes arrive as a shared `MarimoTable` backed by Flechette. Use
[https://github.com/uwdata/flechette](https://github.com/uwdata/flechette) as
the table API reference. Read a column with `getChild()`, and call `toArray()`
when a component needs row objects.

Treat the table as immutable.

## Add dependencies

When the page needs another package, run Deno's package manager from the view
root so it updates `deno.json` and `deno.lock` together:

```console
deno add --frozen=false --save-exact REGISTRY:PACKAGE@VERSION
```

Replace `REGISTRY`, `PACKAGE`, and `VERSION` with the exact dependency required
by the page. Import the alias written to `deno.json`. Deno accepts registry
package subpaths and explicit local aliases when a package's documentation calls
for them.

Keep `minimumDependencyAge` and the frozen lockfile policy intact. Commit both
`deno.json` and `deno.lock` after adding or changing a dependency. Use
`--frozen=false` for that intentional update. Normal builds remain frozen.

## Work within the React project

- Build with the React 19 and Deno versions pinned in `deno.json` and
  `deno.lock`.
- Keep the application entry in `src/main.tsx` and compose page components from
  `src/App.tsx` or focused modules under `src/`.
- Keep page styles in `src/style.css` or local CSS modules imported by the
  component that owns them.
- Put static files under `public/` and reference them from the page. The
  provider copies that directory into the built artifact.
- Prefer React state and browser APIs already available in the project.

Studio's React build runs type checking before bundling. Treat that build as the
acceptance boundary for declarations, imports, and packaged assets.

## Visual direction

Keep the presentation calm and focused on the data. Use the current view CSS
as the visual baseline: restrained headings, readable labels, neutral surfaces,
fine borders, and color for selection or analytical meaning. Preserve the
view's distinct audience and interaction model. Check phone, tablet, desktop,
and short landscape layouts, including populated controls and long values.
