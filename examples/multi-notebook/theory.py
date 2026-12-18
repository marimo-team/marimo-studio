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
    # The fair coin

    Flip a fair coin ten times. Each sequence has the same chance, but some head
    counts can occur in more sequences than others. The middle of the chart is
    tallest because five heads can be arranged in the most ways.
    """)
    return


@app.cell
def _(FLIPS, head_probabilities):
    expected_heads = FLIPS * 0.5
    probabilities = head_probabilities(0.5)
    probability_of_five = round(probabilities[5] * 100, 2)
    return expected_heads, probabilities, probability_of_five


@app.cell
def probability_chart(mo, probabilities, probability_chart_svg):
    mo.Html(probability_chart_svg(probabilities, "#34705b"))
    return


if __name__ == "__main__":
    app.run()
