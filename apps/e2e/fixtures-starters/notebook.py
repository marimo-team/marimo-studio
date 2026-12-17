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


if __name__ == "__main__":
    app.run()
