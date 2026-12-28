# /// script
# requires-python = ">=3.10,<3.15"
# dependencies = [
#     "altair>=5.5",
#     "marimo>=0.26.0",
# ]
#
# [tool.marimo-studio]
# default = "page"
# ///

import marimo

app = marimo.App()


@app.cell
def _():
    import altair as alt
    import marimo as mo

    return alt, mo


@app.cell
def _():
    revenue = {"Jan": 60, "Feb": 80, "Mar": 70, "Apr": 90, "May": 110, "Jun": 120}
    return (revenue,)


@app.cell
def _(alt):
    def bars(revenue, target):
        """Draw a bar for each month, darker once it reaches the target."""
        months = alt.Data(
            values=[
                {"month": month, "revenue": amount, "reached": amount >= target}
                for month, amount in revenue.items()
            ]
        )
        height = alt.Scale(domain=[0, max(revenue.values())])
        colors = alt.Scale(domain=[True, False], range=["#4c78a8", "#c3d3e3"])
        chart = alt.Chart(months).mark_bar(cornerRadiusEnd=2)
        line = alt.Chart(alt.Data(values=[{"target": target}]))
        return (
            alt.layer(
                chart.encode(
                    alt.X("month:N", sort=None, title=None),
                    alt.Y("revenue:Q", axis=None, scale=height),
                    alt.Color("reached:N", legend=None, scale=colors),
                ),
                line.mark_rule(strokeDash=[5, 4], strokeWidth=1.5).encode(
                    alt.Y("target:Q")
                ),
            )
            .properties(
                width=330, height=100, usermeta={"embedOptions": {"actions": False}}
            )
            .configure_axis(
                labelAngle=0,
                labelFontSize=14,
                labelPadding=8,
                ticks=False,
                domain=False,
            )
            .configure_view(strokeWidth=0)
        )

    return (bars,)


@app.cell
def _(mo):
    target = mo.ui.slider(60, 120, step=10, value=100, label="Target", show_value=True)
    return (target,)


@app.cell
def _(bars, mo, revenue, target):
    chart = bars(revenue, target.value)
    mo.vstack([target, chart])
    return


@app.cell
def _(revenue, target):
    latest = revenue["Jun"]
    gap = latest - target.value
    summary = {
        "latest": latest,
        "target": target.value,
        "result": f"${abs(gap)}k {'above' if gap >= 0 else 'below'} target",
    }
    return (summary,)


if __name__ == "__main__":
    app.run()
