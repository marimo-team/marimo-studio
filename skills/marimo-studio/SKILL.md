---
name: marimo-studio
description: >-
  Create, change, check, and share views of marimo notebooks. Use for the page
  of a view, the notebook results it shows, and static exports. Use
  `marimo pair` for the notebook's own cells.
---

# Author Studio views

A view is a page that shows what a marimo notebook computes. The notebook
belongs to marimo and holds the data, the computation, and the controls. The
view holds layout, wording, style, and what happens in the browser.

Commands below start with `marimo-studio`. Run them as
`uvx --with "marimo>=0.26.0" marimo-studio`, or as `uv run marimo-studio` in a
project that has Studio. Each takes the notebook first, then the view.

## The loop

1. **Open the notebook.** Run this in the background and leave it running. Give
   the user the `studio` link, which signs one browser in once.

   ```sh
   marimo-studio open notebook.py --json
   ```

   It uses the marimo that already has the notebook open, or starts one. If the
   notebook imports packages, add them with `--with` before `marimo-studio`, or
   pass `--sandbox` when its script header lists them. If cells fail, `open` says
   so on stderr. Stop it with Ctrl+C.

2. **See what a page can show.**

   ```sh
   marimo-studio results notebook.py --json
   ```

   Each result has the `reference` to write on the page and a short `preview`.
   Treat previews as private data. When nothing is `ready`, the notebook has not
   run, so ask the user to run it in marimo.

3. **Pick or create the view.** Change an existing view when the user asks to edit
   one.

   ```sh
   marimo-studio view list notebook.py
   marimo-studio view create notebook.py dashboard
   ```

   `view starters` lists other starting points, such as slides, a PDF report, or
   a React app. Pass one with `--starter`. The starter places every named cell,
   so a first page works at once.

4. **Edit the view's files** in `studio/notebook/dashboard/`. Read its `AGENTS.md`
   first, then `DESIGN.md` if there is one. Studio builds on every save and the
   open page follows.

5. **Check it.**

   ```sh
   marimo-studio check notebook.py dashboard --runtime
   ```

   It names each cell or value the page asks for that the notebook does not have,
   with the file and line. Fix every problem, or tell the user why one stays.

6. **Look at the page** in a browser. Move a control and see that the results
   follow. A failed build leaves the last good page in place, so trust `check`
   before a page that looks fine.

Add `--json` to any command for structured output.

## Change the notebook with `marimo pair`

`marimo pair` works on the running notebook, so the user sees each change in
marimo and the page follows.

```sh
marimo pair list
marimo pair execute --notebook NOTEBOOK_ID --file - <<'PY'
import marimo._code_mode as cm
async with cm.get_context() as ctx:
    for cell in ctx.cells.values():
        print(cell.id, cell.status, cell.code)
PY
```

`open --json` prints the ID as `attach`. Read `marimo pair --help` before the
first change. Do not edit the file of a notebook that is open.

Give a cell a name when a page should show it, and compute there every number the
page needs. If there is no notebook yet, write a small one in marimo's file
format, open it, and go on with `marimo pair`.

## Put results on the page

| To show                                            | Write                                               |
| -------------------------------------------------- | --------------------------------------------------- |
| A named cell with its controls, output, and errors | `<marimo-cell name="summary"></marimo-cell>`        |
| One variable as marimo displays it                 | `<marimo-output value="chart"></marimo-output>`     |
| A number, a text, or data for a script             | `<strong mo-value="metrics.total"></strong>`        |
| A file a provider renders, such as a Typst PDF     | `<marimo-output render="main.typ"></marimo-output>` |

- Never write a number, date, category, or claim from the notebook into the page.
- To let a reader change an input, show the cell of its marimo control.
- Keep these elements inside `#app-shell`, and leave marimo's output below them
  alone. Style it through CSS variables such as `--marimo-cell-font` and
  `--marimo-cell-accent`
  ([styling](https://marimo-team.github.io/marimo-studio/guide/styling)).
- Page code imports `connect` from `marimo-studio`. See
  [projections](references/projections.md).

`view.toml` says what the page may do. Starters grant
`capabilities = ["run", "controls", "values"]`. Without `controls`, controls are
read-only. `edit`, `execute`, and `code` hand the page the notebook's source or
kernel, so add one only when the user asks.

## Share it

```sh
marimo-studio export notebook.py dashboard -o dist/dashboard
marimo-studio serve notebook.py
```

`export` writes static files, and exits with status 1 when cells failed. Open
them over HTTP, for example with
`python -m http.server --directory dist/dashboard`. `states.yaml` beside
`view.toml` lists the control settings a reader can
[switch between](https://marimo-team.github.io/marimo-studio/guide/recorded-states).
`serve` gives each reader a notebook of their own behind a password.

When you finish, tell the user the view, the files you changed, what you checked,
and any warning that stays.

## Read more when you need it

| Read                                     | For                                                                              |
| ---------------------------------------- | -------------------------------------------------------------------------------- |
| [projections](references/projections.md) | Values and tables in page code, declared values, another notebook, custom charts |
| [authoring](references/authoring.md)     | New files, browser packages, renaming, edits beside other people, the Python API |
| [gotchas](references/gotchas.md)         | A command, build, or page that fails                                             |
| [lens](references/lens.md)               | Feedback the user points at on the page                                          |

`marimo-studio COMMAND --help` describes each command, and the
[documentation](https://marimo-team.github.io/marimo-studio/llms.txt) has the
guides.
