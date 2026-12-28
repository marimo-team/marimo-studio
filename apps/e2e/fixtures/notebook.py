# /// script
# requires-python = ">=3.12"
#
# [tool.marimo-studio]
# default = "runner"
# ///

import marimo

__generated_with = "0.24.0"
app = marimo.App()


@app.cell
def setup():
    import time

    import marimo as mo

    return mo, time


@app.cell
def summary(mo, time):
    stamp = time.time_ns()
    print("summary ran")
    mo.md(f"<p id='summary'>Run {stamp}</p>")
    return (stamp,)


@app.cell
def paced(mo, time):
    # A page shows what this cell last displayed while it runs again.
    time.sleep(0.5)
    mo.output.replace(mo.md(f"<p id='paced'>Pass {time.time_ns()}</p>"))
    return


@app.cell
def broken():
    1 / 0
    return


@app.cell
def refused():
    raise ValueError("refused detail")
    return


@app.cell
def medals():
    import pandas as pd

    frame = pd.DataFrame({"athlete": ["Ada", "Grace", "Linus"], "medals": [3, 5, 2]})
    frame
    return (frame,)


@app.cell
def medal_chart(frame):
    import plotly.express as px

    px.bar(frame, x="athlete", y="medals")
    return


@app.cell
def identity(mo):
    mo.md(
        r"""
        ## Euler's identity

        $e^{i\pi} + 1 = 0$
        """
    )
    return


@app.cell
def level(mo):
    slider = mo.ui.slider(1, 10, value=3, label="Level")
    slider
    return


@app.cell
def threshold(mo):
    threshold = mo.ui.slider(0, 1000, value=10, label="Threshold")
    threshold
    return (threshold,)


@app.cell
def threshold_out(mo, threshold):
    mo.md(f"<p id='threshold-out'>Threshold {threshold.value}</p>")
    return


@app.cell
def counter(mo):
    import anywidget
    import traitlets

    class Counter(anywidget.AnyWidget):
        _esm = """
        function render({ model, el }) {
          const button = document.createElement("button");
          const show = () => {
            button.textContent = `count is ${model.get("count")}`;
          };
          button.addEventListener("click", () => {
            model.set("count", model.get("count") + 1);
            model.save_changes();
          });
          model.on("change:count", show);
          show();
          el.appendChild(button);
        }
        export default { render };
        """
        count = traitlets.Int(0).tag(sync=True)

    counter = mo.ui.anywidget(Counter())
    counter
    return (counter,)


@app.cell
def counter_out(counter, mo):
    mo.md(f"<p id='counter-out'>Clicks {counter.value['count']}</p>")
    return


@app.cell
def roster(frame, mo):
    mo.ui.table(frame)
    return


@app.cell
def plain():
    # marimo shows a bare string as HTML. This object shows as text/plain.
    class Plain:
        def _mime_(self):
            return ("text/plain", "plain text")

    Plain()
    return


@app.cell
def attachment(mo):
    import base64 as _base64

    # A 1x1 PNG, which marimo serves as a virtual file below `./@file/`.
    mo.image(
        _base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
        )
    )
    return


@app.cell
def report(time):
    import matplotlib.pyplot as _plt
    import numpy as _np
    import pandas as _pd
    import plotly.express as _px

    _stamp = time.time_ns()
    metrics = {"total": 42, "label": "Ada", "rows": [1, 2, 3], "stamp": _stamp}
    # Each run gets its own edition, which a render reads as JSON.
    edition = _stamp // 1_000
    large = _pd.DataFrame({"x": _np.arange(100_000), "y": _np.arange(100_000) * 0.5})
    chart = _px.bar(x=["Ada", "Grace"], y=[3, _stamp % 7], title="Medals")
    figure, _axes = _plt.subplots(figsize=(3, 2))
    _axes.plot([1, 2, 3], [3, 1, _stamp % 5])
    return chart, edition, figure, large, metrics


@app.cell
def choices(mo):
    size = mo.ui.slider(1, 4, value=1, label="Size")
    color = mo.ui.dropdown(["red", "blue"], value="red", label="Color")
    mo.hstack([size, color])
    return color, size


@app.cell
def choice_out(color, mo, size):
    picked = f"{color.value} {size.value}"
    mo.md(f"<p id='choice-out'>Picked {picked}</p>")
    return (picked,)


@app.cell
def sketch():
    import matplotlib.pyplot as _plt

    bars, _axes = _plt.subplots(figsize=(2, 1))
    _axes.bar(["Ada", "Grace"], [3, 5])
    bars
    return (bars,)



@app.cell
def kinds(mo):
    import datetime as _datetime

    mo.vstack(
        [
            mo.ui.slider(0, 100, value=20, label="Kind slider"),
            mo.ui.range_slider(0, 100, value=[10, 30], label="Kind span"),
            mo.ui.number(0, 100, value=5, label="Kind number"),
            mo.ui.dropdown(["All", "East"], value="All", label="Kind dropdown"),
            mo.ui.multiselect(["a", "b"], value=["a"], label="Kind tags"),
            mo.ui.radio(["fast", "slow"], value="fast", label="Kind mode"),
            mo.ui.checkbox(value=False, label="Kind check"),
            mo.ui.switch(value=False, label="Kind toggle"),
            mo.ui.text(value="hello", label="Kind note"),
            mo.ui.date(value=_datetime.date(2026, 1, 1), label="Kind day"),
            mo.ui.button(label="Kind press"),
        ]
    )
    return


if __name__ == "__main__":
    app.run()
