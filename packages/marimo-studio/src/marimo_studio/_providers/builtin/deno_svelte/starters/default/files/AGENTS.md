# Svelte starter instructions

Follow the `marimo-studio` skill for notebook ownership, projection selection,
view lifecycle, and validation. This file covers the Svelte project supplied by
this starter.

## Project intent

Keep this section current with the user's audience, analytical goal, concrete
project details, aesthetic direction, interaction priorities, and approved
library or framework preferences. Preserve decisions that should guide later
agents.

## Use the supplied Studio integration

The target array in the `{#each ... as name}` block in `src/App.svelte` starts
with each enabled notebook cell that may display output, including literal
Markdown, in document order. Edit that array and its surrounding markup to keep,
reorder, group, or replace targets as the component design develops.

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

Treat the table as immutable.

## Add dependencies

Studio builds with the frozen `deno.lock`, so builds never change dependencies.
Add a package with one intentional update from the view root. Run the Deno from
`marimo-studio[deno]` through the Python interpreter of the environment that
runs Studio, so the update and later builds use the same Deno. From marimo code
mode, that interpreter is the kernel's `sys.executable`. Use `--package-json` so
Vite resolves application dependencies through `package.json` and the installed
`node_modules` tree:

```console
python -m deno add --package-json --frozen=false --save-exact \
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
dependency.

## Work within the Svelte project

- Use Svelte 5 runes such as `$state` and `$derived` for local browser state.
- Keep the application entry in `src/main.ts` and compose the page from
  `src/App.svelte` or focused components under `src/`.
- Keep page styles in `src/style.css` or component-owned `<style>` blocks.
- Put static files under `public/` and reference them from the page. Vite copies
  that directory into the built artifact.
- Use the versions pinned by `package.json`, `deno.json`, and `deno.lock`.
  TypeScript source imports may retain their `.ts` suffix.

Studio's Svelte build runs `svelte-check` before Vite. Treat a build with no
unexplained warnings as the acceptance boundary for actions, runes, imports, and
packaged assets.

## Link custom results to notebook inputs

Keep projection hosts explicit in authored source. Custom regions need every
kernel input, a readable label, and a rendering-source reference such as
`{"path":"src/App.svelte"}`. Keep these attributes on authored elements outside
native output subtrees. Follow the installed Studio skill's
`references/projections.md` for the shared contract:

```python
import agent_plugins

skill = agent_plugins.locate("marimo-studio").skill("marimo-studio")
print(skill.file("references/projections.md").read_text())
```

## Maintain project ignore rules

You own this view project's `.gitignore`. When adding libraries, extensions, or
build tools, ignore their generated files, caches, local configuration, and
secrets. Keep authored source, dependency manifests, and lockfiles tracked.
Studio keeps its own build state and lock files out of Git. Check
`git status --short --ignored` after running new tooling and update the view's
ignore rules before committing.
