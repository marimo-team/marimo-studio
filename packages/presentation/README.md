# @marimo-studio/presentation

The [page runtime](src/runtime.ts) connects a view’s HTML to notebook
results. It updates `<marimo-cell>`, `<marimo-output>`, and elements with
`mo-value` when a notebook the page reads publishes new results.

The [JavaScript API](src/api.ts) lets view authors use `connect()` to
read values, follow changes, and run cells when permitted. `lab:total` names a
result of the notebook the view declares as `lab`.
