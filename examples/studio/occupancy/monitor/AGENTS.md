# Observable Notebook Kit view

Edit `src/index.html` using Notebook Kit's `<notebook>` and `<script>` cell
format. Studio builds it with the project's locked Deno and Vite dependencies.
`src/page.tmpl` supplies the page shell and `src/style.css` supplies styling.
Keep the template's `<main id="app-shell">` around the notebook output.

Put Studio projection hosts in `type="text/html"` cells or the page template:

```html
<script id="3" type="text/html">
    <marimo-cell name="controls"></marimo-cell>
    <marimo-output value="summary"></marimo-output>
</script>
```

To use live notebook data in Observable expressions, keep a `mo-value` host for
the value in an HTML cell and follow it by name with the supplied generator:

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
host lets Studio inspect and authorize the selector. Keep it independent of cells
that consume its value.

Use literal targets or conditional expressions with literal branches for
Prepared exports. Unbounded interpolated selectors require
`data-marimo-allow="*"` and the server or browser host. Observable can
recreate these hosts as its inputs change. Put projections in HTML cells rather
than constructing them in JavaScript strings or Markdown. Studio authorizes each
authored host and owns its native output subtree.

Configure native control combinations in `states.yaml` for Prepared exports. An
omitted state file captures the initial notebook state.

Keep shared computation, data loading, controls, and domain decisions in the
marimo notebook. Use Observable cells for this view's presentation and local
interaction. Build-time interpreter cells and database queries are rejected.
Relative `FileAttachment` assets under `src/` are included in builds. Bare npm
imports are bundled by Vite. Notebook Kit's `npm:` and `jsr:` imports use remote
browser modules, so use bare imports for views that must work offline.

Pin added npm dependencies in `package.json`, then regenerate `deno.lock` with
`deno install --frozen=false --node-modules-dir=auto --no-save`. Source exposes
the lockfile as read-only. Keep authored inputs in `src/` and public assets in
`public/`. Build failure retains the last published preview.

## This view

Follow `DESIGN.md` for the Room 01 field-notebook treatment. The native
`analysis_scope_control` and `metric_control` cells select 12 prepared states.
Consume `occupancy_summary`, `selected_sensor_series`, and `daily_room_profile`
through explicit HTML value hosts. `src/monitor.js` formats those results and
builds Observable Plot charts. Keep baseline, anomaly, and occupancy
calculations in `occupancy.py`. Build and test this view as a snapshot
export, including all scopes and signals.
