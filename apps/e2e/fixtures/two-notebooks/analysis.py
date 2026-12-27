# /// script
# dependencies = ["marimo-studio"]
#
# [tool.marimo-studio]
# default = "dashboard"
#
# [tool.marimo-studio.sources.rates]
# notebook = "rates.py"
# ///

import marimo

app = marimo.App()


@app.cell
def _():
    import marimo as mo

    return (mo,)


@app.cell
def amount(mo):
    slider = mo.ui.slider(0, 10, value=4)
    slider
    return (slider,)


@app.cell
def _(slider):
    doubled = slider.value * 2
    return (doubled,)


if __name__ == "__main__":
    app.run()
