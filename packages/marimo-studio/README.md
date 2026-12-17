<p align="center">
  <a href="https://marimo-team.github.io/marimo-studio/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://marimo-team.github.io/marimo-studio/brand/marimo-studio-lockup-horizontal-dark.svg">
      <img alt="marimo-studio" src="https://marimo-team.github.io/marimo-studio/brand/marimo-studio-lockup-horizontal-light.svg" width="360">
    </picture>
  </a>
</p>

<p align="center">
  <a href="https://marimo-team.github.io/marimo-studio/examples/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://marimo-team.github.io/marimo-studio/showcase/marimo-studio-wall-dark.webp">
      <img alt="Four example notebooks, each heading a column of its four views" src="https://marimo-team.github.io/marimo-studio/showcase/marimo-studio-wall-light.webp" width="100%">
    </picture>
  </a>
</p>

<p align="center">
  <a href="https://github.com/marimo-team/marimo-studio/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/marimo-team/marimo-studio/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://pypi.org/project/marimo-studio/"><img alt="PyPI" src="https://img.shields.io/pypi/v/marimo-studio.svg"></a>
  <a href="https://pypi.org/project/marimo-studio/"><img alt="Python 3.10 through 3.14" src="https://img.shields.io/badge/python-3.10%E2%80%933.14-blue.svg"></a>
</p>

**Turn your marimo notebook into any document.** Use your
[marimo](https://marimo.io/) notebook's outputs as building blocks. Place a
chart, a table, or a single number in a web page, a slide deck, or a paper, and
keep all of your Python in the notebook.

Each document is a view: an ordinary project in its own folder beside the
notebook, which you or a coding agent can edit with any tool. A view places a
whole cell with its controls, one output such as a figure, or a value that you
format yourself. Pages stay live, so changing a control updates every result
that reads it, and PDFs compile again with the new values. Every result traces
back to the notebook cell that computed it.

Studio runs in front of a marimo host. It reads the notebook's results through
marimo's host protocol, serves each view with the operations its project
grants, and builds the view from its source whenever that source changes.

You can start from HTML, React, Svelte, Reveal.js, Observable Notebook Kit,
Quarto, Typst, or LaTeX, and bring any other framework, template, or build tool
with a
[view provider](https://marimo-team.github.io/marimo-studio/guide/view-providers),
a Python package.

Studio is experimental and changing rapidly. Pin `marimo-studio` and
third-party view providers in saved projects.

## Outputs as building blocks

Two cells from a notebook that solves an optimization problem:

```python
@app.cell
def solution(q, solve):
    solution = solve(q)
    return (solution,)


@app.cell
def level_curves(bowl, draw_problem, region, solution):
    problem_figure = draw_problem(region, bowl, solution)
    problem_figure
    return (problem_figure,)
```

An HTML page places the figure and the optimal value:

```html
<marimo-output value="problem_figure"></marimo-output>
<p>The optimal value is <strong mo-value="solution.value"></strong>.</p>
```

A Typst report places the same two results in a PDF:

```typst
#import "marimo.typ": marimo_output, marimo_value

#marimo_output("problem_figure", width: 100%)
The optimal value is #marimo_value("solution.value", default: 0).
```

The notebook computes both results, and each view places them in its own
format:

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://marimo-team.github.io/marimo-studio/figures/output-value-wide-dark.webp">
    <img alt="The solution and level_curves cells in marimo, with the level-curve figure under level_curves, beside the HTML page and the Typst PDF. The page and the PDF show the same figure and state the optimal value." src="https://marimo-team.github.io/marimo-studio/figures/output-value-wide-light.webp" width="100%">
  </picture>
</p>

The page shows the figure as marimo renders it. The PDF draws it as a vector
graphic at the width the Typst source places it.

[What is Studio?](https://marimo-team.github.io/marimo-studio/what-is-studio)
explains the model,
[How Studio works](https://marimo-team.github.io/marimo-studio/how-studio-works)
shows how a page receives your notebook's results, and the
[Quadratic programs](https://marimo-team.github.io/marimo-studio/examples/quadratic-programs)
example shows both views next to the notebook.

## Get started

Open one of your marimo notebooks with Studio:

```console
uvx marimo-studio open analysis.py
```

`open` attaches to a running marimo host that serves the notebook, or starts
`marimo edit --headless` with the `marimo` on your `PATH`, and prints a Studio
link. Open the link, click **Add view**, choose **HTML document**, and create
the view. Source and Preview open side by side. Edit the view's files in Source or in
your own editor, and Preview rebuilds when you save.
[uv](https://docs.astral.sh/uv/) supplies `uvx`.

The marimo that Studio starts must serve the host protocol, and the
notebook's packages must import in its environment. Pass the command that
runs it with `--marimo`, and marimo's own arguments after `--`:

```console
uvx marimo-studio open analysis.py --marimo "uv run --with polars marimo"
```

To work with a coding agent, paste this request into Claude Code, Codex, or
another terminal agent:

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and create
a scrollytelling report and a slide deck explaining calculus basics.
```

The agent reads the instructions Studio ships for coding agents, writes the
calculus in Python cells, builds both views, and gives you their links.

[Getting started](https://marimo-team.github.io/marimo-studio/guide/getting-started) walks through a first view,
and [Author with a coding agent](https://marimo-team.github.io/marimo-studio/guide/coding-agents) covers working
with an agent.

## Examples

The examples build four views from each notebook:

- [Quadratic programs](https://marimo-team.github.io/marimo-studio/examples/quadratic-programs): a Reveal.js
  lecture, an HTML explainer, a Svelte and D3 lab, and a Typst report.
- [Rio 2016 athletes](https://marimo-team.github.io/marimo-studio/examples/athletes): an HTML overview, a Mosaic
  explorer, a Three.js presentation, and a Quarto paper.
- [Earthquake watch](https://marimo-team.github.io/marimo-studio/examples/earthquakes): an Observable Plot story,
  a MapLibre operations map, a Reveal.js briefing, and a Quarto bulletin.
- [Building occupancy](https://marimo-team.github.io/marimo-studio/examples/occupancy): a Notebook Kit monitor, a
  PDF field report, a LaTeX journal paper, and a Recharts model review.

D3, Mosaic, Three.js, MapLibre, Observable Plot, and Recharts run in the
views' own code and draw the values those views read from the notebook. A
page can load any JavaScript library the same way.

## Serve or export a view

Serve the notebook's views to readers, each with a marimo process of their
own, after they sign in with the password in `password.txt`:

```console
uvx marimo-studio serve analysis.py --token-password-file password.txt
```

Or export the `dashboard` view as a static site:

```console
uvx marimo-studio view export dashboard --target analysis.py --output dist/dashboard
```

The export runs the notebook on your machine, records the results for each
state the view's `states.yaml` declares as a
[marimo-export](https://marimo-team.github.io/marimo-export/) recording, and
leaves the notebook source out of the site. A notebook whose Studio configuration sets `host = "browser"` runs
in each reader's browser through [Pyodide](https://pyodide.org/) instead.
[Export a view](https://marimo-team.github.io/marimo-studio/guide/export) compares the two kinds of export.

## Documentation

[Guide](https://marimo-team.github.io/marimo-studio/guide/) ·
[Examples](https://marimo-team.github.io/marimo-studio/examples/) ·
[Reference](https://marimo-team.github.io/marimo-studio/reference/) ·
[Compatibility](https://marimo-team.github.io/marimo-studio/reference/compatibility) ·
[Troubleshooting](https://marimo-team.github.io/marimo-studio/guide/troubleshooting)

Report bugs through [GitHub Issues](https://github.com/marimo-team/marimo-studio/issues).
See the [security policy](https://github.com/marimo-team/marimo-studio/blob/main/SECURITY.md)
for private reports.

## License

[Apache License 2.0](https://github.com/marimo-team/marimo-studio/blob/main/LICENSE).
