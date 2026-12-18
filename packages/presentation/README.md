# @marimo-studio/presentation

The [page runtime](src/runtime.ts) connects a view’s HTML to notebook
results. It updates `<marimo-cell>`, `<marimo-output>`, and elements with
`mo-value` when the selected source publishes new results.

The [JavaScript API](src/api.ts) lets view authors use `connect()` to
read values, follow changes, and run cells when permitted. On a page with
several sources, `connect("lab")` selects the source named `lab`.
