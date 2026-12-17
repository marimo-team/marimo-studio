import marimo

__generated_with = "0.26.0"
app = marimo.App()


@app.cell
def _():
    import marimo as mo

    return (mo,)


@app.cell
def flavors(mo):
    flavors = mo.ui.multiselect(
        options=[f"Flavor {number}" for number in range(1, 13)], label="Flavors"
    )
    flavors
    return (flavors,)


if __name__ == "__main__":
    app.run()
