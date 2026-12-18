# /// script
# requires-python = ">=3.11"
# dependencies = ["marimo>=0.26.0"]
# ///

import marimo

__generated_with = "0.26.0"
app = marimo.App()


@app.cell
def _():
    import marimo as mo

    from coin_math import FLIPS, head_probabilities, probability_chart_svg

    return FLIPS, head_probabilities, mo, probability_chart_svg


@app.cell
def _(mo):
    mo.md("""
    # The adjustable coin

    Predict which head count will have the tallest bar in ten independent flips
    when heads is more likely. Use the slider to test your prediction.
    """)
    return


@app.cell
def coin_bias(mo):
    heads_probability = mo.ui.slider(
        start=20,
        stop=80,
        step=5,
        value=70,
        label="Heads probability (%)",
        show_value=True,
        full_width=True,
    )
    heads_probability
    return (heads_probability,)


@app.cell
def _(FLIPS, head_probabilities, heads_probability):
    p = heads_probability.value / 100
    expected_heads = round(FLIPS * p, 1)
    probabilities = head_probabilities(p)
    return expected_heads, probabilities


@app.cell
def probability_chart(mo, probabilities, probability_chart_svg):
    mo.Html(probability_chart_svg(probabilities, "#205ae4"))
    return


if __name__ == "__main__":
    app.run()
