import marimo

__generated_with = "0.24.0"
app = marimo.App()


@app.cell
def setup():
    import marimo as mo

    return (mo,)


@app.cell
def level(mo):
    slider = mo.ui.slider(1, 10, value=3, label="Level")
    slider
    return (slider,)


@app.cell
def squared(mo, slider):
    total = slider.value * slider.value
    mo.md(f"Squared: {total}")
    return (total,)


@app.cell
def trend(mo):
    # A chart at a fixed width, as Altair and Plotly draw one by default.
    mo.Html(
        '<svg role="img" aria-label="Trend" width="960" height="120">'
        '<rect width="960" height="120" fill="currentColor" opacity="0.08"/>'
        '<polyline points="0,110 240,80 480,90 720,40 960,20" fill="none" '
        'stroke="currentColor" stroke-width="2"/></svg>'
    )
    return


@app.cell
def readings(mo):
    mo.ui.table(
        [{f"sensor_{index:02}": index * 1000 + row for index in range(16)} for row in range(3)],
        selection=None,
    )
    return


if __name__ == "__main__":
    app.run()
