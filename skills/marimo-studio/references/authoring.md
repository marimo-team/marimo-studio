# Files, packages, and edits beside other people

## Add files

`view inspect notebook.py dashboard` lists a view's files. Write new ones in the
view's folder with any editor.

- **HTML.** Refer to a stylesheet or script by its relative path. The build copies
  it to the same place.

  ```html
  <link rel="stylesheet" href="./styles/app.css" />
  <script type="module" src="./scripts/app.mjs"></script>
  ```

- **React, Svelte, Reveal.js, Notebook Kit.** Put components, hooks, and styles
  below `src/` and import them from the starter's code.

A view builds from files inside its own folder. Copy a component that two views
use into each. Leave `.artifacts/` and `.locks/` to Studio.

Keep decisions that should last, such as the audience and the visual direction, in
the view's `DESIGN.md`. Without one, follow
[marimo's design guidance](https://raw.githubusercontent.com/marimo-team/marimo/refs/heads/main/DESIGN.md).

## Add browser packages

React, Svelte, Reveal.js, and Notebook Kit views use the Deno that
`marimo-studio[deno]` installs. Run it from the view's folder, with the flags its
`AGENTS.md` names, and keep `deno.lock` with the change:

```sh
uvx --from "marimo-studio[deno]" python -m deno add --frozen=false npm:vega-embed@6
```

## Rename or replace a view

`view rename notebook.py report summary` changes the name and the address, and
keeps the files. To move a view to another starter, create the new one under a
second name, check it, remove the old one, and rename the new one. Run
`view default` again if the old view came first.

## Edit beside other people

Studio's **Code** pane and any editor write the same files. When someone else may
be editing, read a file with its revision and write against it:

```sh
marimo-studio view read notebook.py dashboard index.html --json

marimo-studio view write notebook.py dashboard index.html \
  --expected-revision sha256:... \
  --catalog-generation 0123... \
  --view-generation abcd... \
  --from index.html
```

Pass the three values that `view read` printed. `--from -` reads stdin. With
`--json`, `view write` prints the values for the next write.

`source-conflict` means someone saved first. Read again, keep both changes, and
write against the new revision.

Several files that only work together can wait for each other:

```sh
marimo-studio view hold notebook.py dashboard --owner refactor --json
marimo-studio view release notebook.py dashboard --token TOKEN
```

The page stays as it is until the release, or until the hold ends after 300
seconds. `--ttl` sets another limit.

## The Python API

`marimo_studio.authoring` has the same operations as coroutines:

```python
import asyncio

from marimo_studio.authoring import open_workspace


async def main() -> None:
    workspace = open_workspace("notebook.py")
    view = await workspace.create_view("dashboard")
    document = await view.read("index.html")
    page = document.content.replace("Dashboard", "Quarterly revenue")
    await view.write("index.html", page, expected_revision=document.revision)
    await view.build()
    report = await view.check()
    for issue in report.issues:
        print(issue.severity, issue.message, issue.advice)


asyncio.run(main())
```

`help(open_workspace)` and `help(view)` describe every method.
