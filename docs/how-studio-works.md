---
title: How Studio works
pageClass: studio-start-page
description: Follow a slider change through a live marimo notebook and see how Studio updates a dashboard while keeping the Python code under your control.
---

# How Studio works

When you move a slider on a dashboard, how does a Python notebook
know to recalculate the result?

The **marimo host** is the program that manages your notebook.
Its [host protocol](https://github.com/marimo-team/marimo/blob/main/protocols/host/guide.md)
is a set of rules for exchanging requests and updates. Studio sends
the new slider setting to the host, and the host tells Studio which
results changed.

## Where is the slider defined?

The [revenue dashboard](guide/getting-started.md) is an HTML **view** of a
notebook. The notebook defines a slider called `target`. The view displays
it wherever you place this line in `index.html`.

```html
<marimo-output value="target"></marimo-output>
```

To change the slider’s range, edit the notebook. To put the slider above
the result, move this line. Studio rebuilds the page with the slider at
its current value.

## What runs when I drag it?

Suppose revenue is **$120k** and you set **Target** to **125**.
Studio sends the new setting to marimo. The **kernel**, the part of
marimo that runs Python, reruns the cell that uses `target.value`.

```python
revenue = 120
_gap = revenue - target.value
```

The gap is now `-5`. The rest of the cell turns it into the message
**$5k below target** and stores it in `result`.

## How does the page update? {#hosts-receive-results-while-the-page-is-open}

The page names the variable it needs.

```html
<p mo-value="result" aria-live="polite"></p>
```

When the page opens, it reads `result` and starts listening for changes.
When marimo reports that `result` changed, the page reads it again and
replaces the text in that paragraph. The slider stays in place.

The same thing happens if you edit the notebook. Change `revenue` to
`130` and run the cell. With the slider still at **125**, the message
becomes **$5k above target**.

## Can readers edit the code?

You can let a teammate try different targets while keeping the formula
read-only. Studio checks each request against both the notebook’s
permissions and the ones you give the view in `view.toml`.

The dashboard uses these [capabilities](concepts/grants-and-capabilities.md).

```toml
capabilities = ["run", "controls", "values"]
```

- `run` lets the dashboard run notebook cells.
- `controls` lets readers move the target slider.
- `values` lets the dashboard read the variables it names, including `result`.

Cell editing requires a separate permission, `edit`. If you also want
to keep the target fixed for readers, omit `controls`.

## Who sees my changes?

While you work in Studio, your live views share the notebook. Change the
target in one view and the others see the new result.

[Serve the dashboard](guide/serve.md) to give each reader a private
kernel. If all the targets are known in advance, you can
[export a static page](guide/export.md) with a saved result for each
setting. That’s how the slider on the Get started page works.
