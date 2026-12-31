# Lens in Studio views

[Lens](https://marimo-team.github.io/marimo-lens/) lets a person select a
rendered result or an authored page region and hand that exact surface to a
code-mode agent. When enabling Lens or addressing selections, print the skill
that Lens packages in the notebook's kernel and follow it:

```python
import marimo_lens

print(marimo_lens.skill().body)
```

`marimo_lens.connect()` returns the notebook's Lens, whose `requests` lists the
open requests. With Lens 0.2, which has neither function, run
`help(marimo_lens.agent)` and follow the skill it names. Reuse that discovery
for the same environment and Lens version. Routine view authoring follows the
conventions for source links and authored regions and needs no Lens setup.

## Enable the dock

Lens runs in the notebook's environment. Start Studio with `marimo-lens` in
its environment:

```sh
uvx --with "marimo>=0.26.0" --with marimo-lens marimo-studio open notebook.py
```

marimo mounts a Lens once a cell that imports marimo runs. Under `open`, every
view whose `view.toml` grants `controls` shows that Lens's dock at the bottom
of the page, outside `#app-shell`, so selections from Preview and from the
notebook reach the same Lens. Add no Lens cell and no projection for it.
`serve` and `export` show no dock.

## Connect results to their producers

Result elements name their producers without extra markup: `<marimo-cell>`,
`<marimo-output>`, and `mo-value` elements write `data-marimo-lens-cell-id`, value
elements add `data-marimo-lens-selector`, and cell elements add
`data-marimo-lens-output-cell-id`. Never write these three attributes by hand.

For a result that page code draws, list its input elements by ID:

```html
<div hidden>
  <span id="revenue-data" hidden mo-value="quarterly_revenue"></span>
</div>
<section
  data-marimo-lens-inputs="revenue-data"
  data-marimo-lens-label="Quarterly revenue"
  data-marimo-lens-render-source='{"path":"index.html"}'
  data-marimo-lens-context
>
  <!-- Render the custom revenue chart here. -->
</section>
```

Lens selects the parent of a hidden element, so group elements that only feed page
code in a hidden container. A hidden element placed directly in `#app-shell`
makes the whole page one target. [Projections](projections.md#connect-custom-results-to-their-producers)
lists the complete source-linking contract.

## Authored regions and PDFs

Lens selects text and layout only inside an element with
`data-marimo-lens-scope`, such as
`<main id="app-shell" data-marimo-lens-scope=".card, header, figure">`. Give a
declared region `data-marimo-lens-target` and a stable, unique `id`. A
selection of authored content names the view page and no notebook cells: edit
the view instead of the notebook.

In Typst and LaTeX renders, figures and cells are selectable automatically.
Wrap inline values in `#marimo_region("summary.rooms", label: "Rooms")[...]`
(Typst) or `\marimoregion[Rooms]{summary.rooms}{...}` (LaTeX) to make those
regions selectable too.

## Address a selection

Use the packaged Lens skill for the feedback lifecycle. Use a request's
`cells` as notebook provenance and `request.mark.target["sources"]` for exact
value selectors. For a target of kind `dom`, use `documentPath`, `domSelector`, and the Studio
view to find the owning source document, then change it, check it, and look at the
page before resolving the selection.
