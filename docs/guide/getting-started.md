---
title: Get started
pageClass: studio-start-page
description: Run Studio locally, edit a Python notebook, and arrange its results in an HTML view.
---

<script setup>
import { withBase } from "vitepress"
</script>

# Get started

This dashboard is a **view** of a Python notebook. Move **Target** to
**125**, then back to **120**. Watch how the message changes.

<llm-exclude>

<iframe
  class="studio-demo"
  title="Try the monthly revenue dashboard"
  :src="withBase('/examples/demo/dashboard/index.html')"
></iframe>

</llm-exclude>

## Run Studio locally {#run-it-locally}

Run this command in a terminal to open the notebook and its view side
by side. Studio creates both in a new `studio-demo/` folder.

```console
uvx marimo-studio demo
```

`uvx` comes with [uv](https://docs.astral.sh/uv/getting-started/installation/).
It downloads Studio and [marimo](https://marimo.io/), the Python notebook
editor, on the first run.

Follow **Open Studio at** in your terminal. **Notebook** is where you
edit Python. **Preview** shows the view as you work. The editor in
**Notebook** first says **Reconnected** because Studio already ran the
notebook for Preview and the editor joins that kernel. You can close the
message and keep working.

## Edit the notebook {#change-the-calculation}

The notebook defines the slider and calculates the message. Try changing
the revenue while keeping the target fixed.

1. In **Preview**, set **Target** to **125**. You’ll see **$5k below target**.
2. In **Notebook**, change `revenue = 120` to `revenue = 130`.
3. Press <kbd>Shift</kbd>+<kbd>Enter</kbd> to run the cell.

Preview now shows **$5k above target**. Move the slider to **130**.
marimo reruns the calculation with your new revenue and the view shows
**On target**.

## Edit the view {#make-the-view-yours}

The view controls where each result appears. To put the slider above
the message, choose **Code** in the toolbar and open `index.html`.
In a narrow window, choose **Code**, then **Preview** to see your edit.

The HTML refers to Python variables by name. Move the `target` line
above the `result` line at the end of `<main>`.

```html
<marimo-output value="target"></marimo-output>
<p mo-value="result" aria-live="polite"></p>
```

Studio saves the HTML as you type. Preview shows the new layout with
the slider still at **130**.

::: details Stop and reopen the demo

Save the notebook, then press <kbd>Ctrl</kbd>+<kbd>C</kbd> in the terminal
to stop Studio. To reopen the project, run this command in the folder
that contains `studio-demo/`.

```sh
# uvx                      Run Studio with marimo
# studio-demo/analysis.py  Notebook saved by the demo

uvx --with "marimo>=0.26.0" \
  marimo-studio open \
  studio-demo/analysis.py
```

:::

## Add a view to your notebook {#use-your-own-notebook}

[Open your notebook in Studio](work-in-studio.md#open-a-notebook) and
give a cell with an output a name. Save the notebook, then choose
**Add view** → **HTML document** → **Create view**.

Preview shows the outputs of your named cells. Open **Code**
to arrange them on the page.

To put results from different notebooks on the same page,
[try the multi-notebook demo](sites.md#try-the-coin-lab).
