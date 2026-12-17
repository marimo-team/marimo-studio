# Verify the built view

Examples assume `view` belongs to the intended notebook and named view, as in
[Work from the saved notebook](../SKILL.md#work-from-the-saved-notebook).

After editing view source, build and inspect freshness:

```python
build = await view.build()
inspection = await view.inspect()
print(build.revision, inspection.freshness)
```

`inspect()` reports development build freshness. A failed build retains the
previous successful artifact, so a working page can still show earlier source.
Repair the inspection diagnostic before continuing. `inspect().freshness`
describes the development build even after a production build.

Building view source does not execute notebook cells. `view.validate()` checks
the saved notebook, the view source, and each projection declaration against
the notebook's cells and definitions:

```python
report = await view.validate()
for issue in report.issues:
    print(issue.severity, issue.code, issue.advice)
```

`report.ok` is false while any issue has `error` severity. Each issue names
the view, the projection target, and the source location to repair.

The runtime level also checks each projection against one run of the notebook
on a marimo host, as
[How commands reach a marimo host](../SKILL.md#how-commands-reach-a-marimo-host)
describes:

```python
report = await view.validate(level="runtime", marimo=("uv", "run", "marimo"))
for issue in report.issues:
    print(issue.stage, issue.code, issue.target, issue.advice)
```

Runtime issues have `stage == "runtime"`. Their checks are under
`report.evidence["runtime"]`.
