# marimo-studio

Build custom views from cell outputs and Python variables in your
[marimo](https://marimo.io/) kernel. Keep the calculations in your notebook
and give each view its own layout. When a cell reruns, Studio updates every
live view that uses its results.

<p align="center">
  <a href="https://marimo-team.github.io/marimo-studio/examples/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://marimo-team.github.io/marimo-studio/showcase/marimo-studio-wall-dark.webp">
      <img alt="Four example notebooks, each heading a column of its four views" src="https://marimo-team.github.io/marimo-studio/showcase/marimo-studio-wall-light.webp" width="100%">
    </picture>
  </a>
</p>

The Python package provides the `marimo-studio` command and the
[Python API](https://marimo-team.github.io/marimo-studio/reference/python-api).
Use either to create, build, and export views. The command also starts
Studio locally and serves live views with a private kernel for each reader.

## Try Studio

Run the demo with [uv](https://docs.astral.sh/uv/getting-started/installation/)
in a directory where you want to keep the project.

```console
uvx marimo-studio demo
```

Open the Studio link and move **Target** to **125**. The dashboard shows
**$5k below target**. You can edit the notebook and the dashboard in
`studio-demo/`.

To compare results from two live notebooks on the same page, run
`uvx marimo-studio demo --multi-notebook`. The command creates
[The Coin Lab](https://marimo-team.github.io/marimo-studio/guide/sites#try-the-coin-lab)
in `studio-coin-lab/`.

[Open your own notebook](https://marimo-team.github.io/marimo-studio/guide/work-in-studio#open-a-notebook)
or [browse examples](https://marimo-team.github.io/marimo-studio/examples/).
