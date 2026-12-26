# Observable Notebook Kit view

Follow the `marimo-studio` skill for notebook ownership, projections, and
verification. This file owns Notebook Kit presentation and dataflow conventions.

Edit `src/index.html` using Notebook Kit's `<notebook>` and `<script>` cell
format. Studio builds it with the project's locked Deno and Vite dependencies.
`src/page.tmpl` supplies the page shell and `src/style.css` supplies styling.
Keep the template's `<main id="app-shell">` around the notebook output.

Put Studio elements in `type="text/html"` cells or the page template:

```html
<script id="3" type="text/html">
    <marimo-cell name="controls"></marimo-cell>
    <marimo-output value="summary"></marimo-output>
</script>
```

To use live notebook data in Observable expressions, keep a `mo-value` element
for the value in an HTML cell and follow it by name with the supplied generator:

```html
<script id="4" type="text/html">
    <span hidden mo-value="total"></span>
</script>
<script id="5" type="module">
import { notebookValue } from "./lib/notebook-value.js";
const total = notebookValue("total");
</script>
<script id="6" type="text/html">
    <p>Total: ${total}</p>
</script>
```

The generator yields the current value and each new one, including Arrow tables,
and stops following when Observable invalidates it. An error stops the generator
and appears in dependent cells. Reload the view after correcting the error. The
host lets Studio inspect and authorize the selector. Keep it independent of
cells that consume its value.

Use literal targets or conditional expressions with literal branches for
recorded exports. Unbounded interpolated selectors require
`data-marimo-allow="*"` and the server or browser host. Observable can recreate
these elements as its inputs change. Put projections in HTML cells rather than
constructing them in JavaScript strings or Markdown. Studio authorizes each
authored element and owns its native output subtree.

Configure native control combinations in `states.yaml` for recorded exports. An
omitted state file captures the initial notebook state.

Keep shared computation, data loading, controls, and domain decisions in the
marimo notebook. Use Observable cells for this view's presentation and local
interaction. Build-time interpreter cells and database queries are rejected.
Relative `FileAttachment` assets under `src/` are included in builds. Bare npm
imports are bundled by Vite. Notebook Kit's `npm:` and `jsr:` imports use remote
browser modules, so use bare imports for views that must work offline.

Studio builds with the frozen `deno.lock`. To add a bundled npm dependency, pin
it in `package.json`, then regenerate `deno.lock` from the view root with the
Deno from `marimo-studio[deno]`, run through the Python interpreter of the
environment that runs Studio:

```console
python -m deno install --frozen=false --node-modules-dir=auto --no-save
```

Source exposes the lockfile as read-only. Keep authored inputs in `src/` and
public assets in `public/`. Build failure retains the last published preview.

## Link custom results to notebook inputs

Keep named HTML value elements independent of the Observable cells consuming
them. Link custom results to every element they consume, and give each region a
readable label and rendering-source reference to `src/index.html` or its owning
module. Follow the installed Studio skill's `references/projections.md` for the
shared contract:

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
