---
layout: home
title: marimo-studio
titleTemplate: false
description: Design pages, slide decks, and papers around a marimo notebook's results, then serve them live or export them as static files.

hero:
  text: Design what readers see. Keep the analysis in marimo.
  tagline: Lay out any page around your notebook with the web and document tools you already know. Placed results stay in step with the notebook, and the page ships live or as static files.
  actions:
    - theme: brand
      text: Get started
      link: ./guide/getting-started
    - theme: alt
      text: What is Studio?
      link: ./what-is-studio
    - theme: alt
      text: Examples
      link: ./examples/

features:
  - icon: |
      <svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
        <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" />
        <path d="M21 3v5h-5" />
        <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" />
        <path d="M8 16H3v5" />
      </svg>
    title: The page keeps up with the analysis
    details: Place a whole cell, one figure, or a single number by name. When the notebook reruns, the page shows the new result, so no number is pasted in by hand or left stale.
    link: ./guide/view-pages
  - icon: |
      <svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
        <path d="m18 16 4-4-4-4" />
        <path d="m6 8-4 4 4 4" />
        <path d="m14.5 4-5 16" />
      </svg>
    title: Design in the tools you know
    details: Lay the page out in HTML or a web framework, or typeset it with Quarto, Typst, or LaTeX. The notebook's sliders and tables work inside it, and a coding agent can draft the view for you.
    link: ./guide/formats
  - icon: |
      <svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="12" cy="12" r="10" />
        <path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" />
        <path d="M2 12h20" />
      </svg>
    title: Hand it to readers
    details: Publish static files to any web host, with controls that switch between results recorded at export. When readers need fresh computation, serve the page with a private notebook session for each reader.
    link: ./concepts/delivery-modes
---

## Place notebook results by name in any format

A view names the notebook variables it shows. The HTML page and the Typst paper
below place the same three variables from `quadratic_program.py`, and Studio
fills each one with the cell's current result:

<StudioPlacement />

[What is Studio?](./what-is-studio) shows the same placements in Quarto and
LaTeX.

## Examples

Each example gives one [marimo](https://marimo.io/) notebook several views,
such as a lecture deck, a linked data explorer, or a journal paper. Every view
on this site is a static export, so its controls switch between recorded
results with no Python running.

<StudioViewMasonry />

[Browse the examples](./examples/) or
[run one locally](./examples/#run-an-example-locally).

## Ask a coding agent

Paste this request into a terminal agent such as Claude Code or Codex:

```text
Run `uvx --with marimo-studio agent-plugins read marimo-studio` and create
a scrollytelling report and a slide deck explaining calculus basics.
```

The agent reads the instructions bundled with `marimo-studio`, writes the
notebook, creates both views, and validates them with the `marimo-studio` CLI.
See [Work with coding agents](./guide/coding-agents).
