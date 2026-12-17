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

**Build custom views from cell outputs and Python variables in your [marimo](https://marimo.io/) kernel.**

Present the same results in a web page, a slide deck, or a report. When
you change a control, marimo reruns the cells that depend on it and Studio
updates each live view that uses their results.

Try an editable dashboard with [uv](https://docs.astral.sh/uv/getting-started/installation/).

```console
uvx marimo-studio demo
```

Open the Studio link and move **Target** to **125**. Change `revenue = 120`
to `revenue = 130` in the Python editor and press **Shift+Enter**.
The dashboard updates to **$5k above target**.

[Try it in your browser](https://marimo-team.github.io/marimo-studio/guide/getting-started)
or [open your own notebook](https://marimo-team.github.io/marimo-studio/guide/work-in-studio#open-a-notebook).

Try [The Coin Lab](https://marimo-team.github.io/marimo-studio/guide/sites#try-the-coin-lab)
to compare results from separate notebooks on the same page.

```sh
uvx marimo-studio demo \
  --multi-notebook  # Start theory.py and lab.py on separate hosts
```

Set **Heads probability** to **75%**. The adjustable coin averages **7.5**
heads in ten flips while the fair coin stays at **5**.

## Build a view

Keep your Python code in the notebook and edit each view in a folder beside
it. Studio connects through marimo’s
[host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host).
You choose which variables each view can read and which actions it can take.

Start with HTML, React, Svelte, Reveal.js, Observable Notebook Kit,
[Quarto](https://quarto.org/), [Typst](https://typst.app/), or
[LaTeX](https://www.latex-project.org/). To use another build tool, write a
[view provider](https://marimo-team.github.io/marimo-studio/guide/view-providers)
in Python.

> [!NOTE]
> Studio is experimental. In saved projects, specify the versions of
> `marimo-studio` and third-party view providers you’ve tested.

## Use the same plot in a page and a report

In the [quadratic program example](https://marimo-team.github.io/marimo-studio/examples/quadratic-programs),
these cells compute a solution and draw a plot.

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

In HTML, use `problem_figure` to display the plot and `solution.value` to
insert the optimal value into a sentence.

```html
<marimo-output value="problem_figure"></marimo-output>
<p>The optimal value is <strong mo-value="solution.value"></strong>.</p>
```

Use the same variables in a Typst report.

```typst
#import "marimo.typ": marimo_output, marimo_value

#marimo_output("problem_figure", width: 100%)
The optimal value is #marimo_value("solution.value", default: 0).
```

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="apps/docs/public/figures/output-value-wide-dark.webp">
    <img alt="The solution and level_curves cells in marimo, with the level-curve figure under level_curves, beside the HTML page and the Typst PDF. The page and the PDF show the same figure and state the optimal value." src="apps/docs/public/figures/output-value-wide-light.webp" width="100%">
  </picture>
</p>

In the browser, you see the plot as marimo renders it. In the PDF, you get
a vector graphic at the width you set in Typst.

[Try the interactive lab](https://marimo-team.github.io/marimo-studio/what-is-studio)
or [see how Studio updates a live view](https://marimo-team.github.io/marimo-studio/how-studio-works).

## Work with a coding agent

Replace `analysis.py` with your notebook’s filename
and paste this request into Claude Code, Codex, or another terminal agent.

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and build
a view from the cell outputs and variables in analysis.py. Preview the
view and check that it updates when the cells rerun.
```

[Work with a coding agent](https://marimo-team.github.io/marimo-studio/guide/coding-agents).

## Examples

Open an example to compare different ways to explore the same data.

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

## Share a view

To [export the dashboard](https://marimo-team.github.io/marimo-studio/guide/export),
run this command in `studio-demo/`. For your own project, use the name
you chose when you created the view.

```sh
kernel="marimo>=0.26.0"  # Run the notebook with marimo
view=dashboard           # View created by marimo-studio demo
target=analysis.py       # Read results from this notebook
output=dist/dashboard    # Write the static site here

uvx --with "$kernel" \
  marimo-studio view export \
  "$view" \
  --target "$target" \
  --output "$output"
```

Publish the contents of `dist/dashboard/` on an HTTPS site. Readers can try
every target you recorded in `states.yaml`.

For new calculations, [serve a private kernel for each reader](https://marimo-team.github.io/marimo-studio/guide/serve)
or [run Python in the browser](https://marimo-team.github.io/marimo-studio/guide/export#the-notebook-in-the-browser).

## Documentation

[Overview](https://marimo-team.github.io/marimo-studio/what-is-studio) ·
[Guide](https://marimo-team.github.io/marimo-studio/guide/) ·
[Examples](https://marimo-team.github.io/marimo-studio/examples/) ·
[Reference](https://marimo-team.github.io/marimo-studio/reference/) ·
[Troubleshooting](https://marimo-team.github.io/marimo-studio/guide/troubleshooting) ·
[Security](SECURITY.md) · [Contributing](CONTRIBUTING.md)

## License

[Apache License 2.0](LICENSE).
