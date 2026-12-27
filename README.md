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
      <source media="(prefers-color-scheme: dark)" srcset="apps/docs/public/showcase/marimo-studio-wall-dark.webp">
      <img alt="Four example notebooks, each heading a column of its four views" src="apps/docs/public/showcase/marimo-studio-wall-light.webp" width="100%">
    </picture>
  </a>
</p>

<p align="center">
  <a href="https://github.com/marimo-team/marimo-studio/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/marimo-team/marimo-studio/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://pypi.org/project/marimo-studio/"><img alt="PyPI" src="https://img.shields.io/pypi/v/marimo-studio.svg"></a>
  <a href="https://pypi.org/project/marimo-studio/"><img alt="Python 3.10 through 3.14" src="https://img.shields.io/badge/python-3.10%E2%80%933.14-blue.svg"></a>
</p>

**Design what readers see. Keep the analysis in [marimo](https://marimo.io/).**
Lay out any page around your notebook with the web and document tools you
already know. Placed results stay in step with the notebook, and the page ships
live or as static files.

Each page is a **view**: an ordinary project folder beside the notebook that
you or a coding agent can edit with any tool. Views place whole cells, single
outputs, or values by name, and readers drive the notebook's controls from the
page. Publish a view as static files with recorded control states, or serve it
with a private notebook session for each reader. Starters include HTML, React,
Svelte, [Quarto](https://quarto.org/), [Typst](https://typst.app/), and
[LaTeX](https://www.latex-project.org/), and a Python
[view provider](https://marimo-team.github.io/marimo-studio/guide/view-providers)
adds any other build tool.

> [!NOTE]
> Studio is experimental and changing rapidly. Pin `marimo-studio` and
> third-party view providers in saved projects.

## Notebook results on a page

Two cells from a notebook that solves a quadratic program:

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

An HTML page places the figure and the optimal value by name:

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

The notebook computes both results, and each view renders them in its own
format:

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="apps/docs/public/figures/output-value-wide-dark.webp">
    <img alt="The solution and level_curves cells in marimo, with the level-curve figure under level_curves, beside the HTML page and the Typst PDF. The page and the PDF show the same figure and state the optimal value." src="apps/docs/public/figures/output-value-wide-light.webp" width="100%">
  </picture>
</p>

The page shows the figure with marimo's own output renderer. The PDF draws it
as a vector graphic at the width the Typst source specifies.

Read [What is Studio?](https://marimo-team.github.io/marimo-studio/what-is-studio)
for what Studio adds over a custom host-protocol client,
[How Studio works](https://marimo-team.github.io/marimo-studio/how-studio-works)
for the gateway and overlay model, and
[Quadratic programs](https://marimo-team.github.io/marimo-studio/examples/quadratic-programs)
to inspect both views beside the notebook.

## Get started

Open a marimo notebook with Studio using [uv](https://docs.astral.sh/uv/):

```console
uvx marimo-studio open analysis.py --marimo "uv run --no-project --with marimo==0.26.0 marimo"
```

`open` attaches to a running marimo host that serves the notebook, or starts
`marimo edit --headless` with `--marimo` (add `--with <pkg>` for packages the
notebook imports), and prints a Studio link. Open the link, click **Add view**,
choose **HTML document**, and edit the view beside Preview.

Install `marimo-studio` beside marimo to open the Studio shell in a dock inside
marimo's own editor:

```console
uv run --no-project --with marimo==0.26.0 --with marimo-studio marimo edit analysis.py
```

To build views with a coding agent, paste this request into Claude Code, Codex,
or another terminal agent:

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and create
a scrollytelling report and a slide deck explaining calculus basics.
```

[Getting started](https://marimo-team.github.io/marimo-studio/guide/getting-started)
builds a first view step by step, and
[Work with coding agents](https://marimo-team.github.io/marimo-studio/guide/coding-agents)
covers the agent workflow.

## Examples

Each example notebook ships with four views:

- [Quadratic programs](https://marimo-team.github.io/marimo-studio/examples/quadratic-programs):
  a Reveal.js lecture, an HTML explainer, a Svelte and D3 lab, and a Typst
  report.
- [Rio 2016 athletes](https://marimo-team.github.io/marimo-studio/examples/athletes):
  an HTML overview, a Mosaic explorer, a Three.js presentation, and a Quarto
  paper.
- [Earthquake watch](https://marimo-team.github.io/marimo-studio/examples/earthquakes):
  an Observable Plot story, a MapLibre operations map, a Reveal.js briefing,
  and a Quarto bulletin.
- [Building occupancy](https://marimo-team.github.io/marimo-studio/examples/occupancy):
  a Notebook Kit monitor, a pdfcn PDF report, a LaTeX journal paper, and a
  Recharts model review.

## Serve or export a view

Serve live views to readers behind a password, with one marimo host per reader:

```console
uvx marimo-studio serve analysis.py --token-password-file password.txt \
  --marimo "uv run --no-project --with marimo==0.26.0 marimo"
```

Or export the `dashboard` view as a folder of static files:

```console
uvx marimo-studio view export dashboard --target analysis.py --output dist/dashboard \
  --marimo "uv run --no-project --with marimo==0.26.0 marimo"
```

An export records each state listed in `states.yaml` as a
[marimo-export](https://marimo-team.github.io/marimo-export/) recording and
keeps the notebook source private. Setting `host = "browser"` in the notebook's
Studio configuration runs the notebook in each reader's browser with Pyodide
instead. See [Export a view](https://marimo-team.github.io/marimo-studio/guide/export)
and [Serve views to readers](https://marimo-team.github.io/marimo-studio/guide/serve).

## Documentation

[Overview](https://marimo-team.github.io/marimo-studio/what-is-studio) ·
[Guide](https://marimo-team.github.io/marimo-studio/guide/) ·
[Examples](https://marimo-team.github.io/marimo-studio/examples/) ·
[Reference](https://marimo-team.github.io/marimo-studio/reference/) ·
[Troubleshooting](https://marimo-team.github.io/marimo-studio/guide/troubleshooting) ·
[Security](SECURITY.md) · [Contributing](CONTRIBUTING.md)

## License

[Apache License 2.0](LICENSE).
