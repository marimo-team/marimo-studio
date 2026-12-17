---
title: Style a view
description: Style your view, cell outputs, and controls with CSS. Set light and dark themes and show loading and error states.
---

# Style a view

Choose **Code** and open `style.css` in the [demo dashboard](getting-started.md).
Add this rule to the end of the file. Preview switches the result to a
serif font. The slider keeps its original typeface.

```css
p[mo-value="result"] {
  font-family: Georgia, serif;
}
```

## Style a page

For a report, you can set colors and fonts on `:root` and give each result
its own layout. This example puts the Python variable `revenue_chart`
inside a bordered panel.

```html
<main id="app-shell" class="report">
  <p class="kicker">Quarterly review</p>
  <section class="card">
    <marimo-output value="revenue_chart"></marimo-output>
  </section>
</main>
```

```css
:root {
  color-scheme: light dark;
  --background: Canvas;
  --foreground: CanvasText;
  --border: color-mix(in srgb, CanvasText 18%, transparent);
  --primary: LinkText;
  --text-font: system-ui, sans-serif;
}

body {
  margin: 0;
  background: var(--background);
  color: var(--foreground);
  font-family: var(--text-font);
}

.report {
  width: min(100% - 2rem, 72rem);
  margin-inline: auto;
  padding-block: clamp(2rem, 7vw, 6rem);
}

.kicker {
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.1em;
  text-transform: uppercase;
}

.card {
  padding: 1.5rem;
  border: 1px solid var(--border);
  border-radius: 0.5rem;
}
```

Write styles inline in an HTML view or import stylesheets in React and Svelte.
Quarto, Typst, and LaTeX views use their own document themes and templates
([Choose a format](formats.md)).

## Follow light and dark

marimo renders cell outputs and controls in the page's theme. It reads a `dark`
or `light` class or `data-theme` on `<body>` or `<html>` first, then the
page's `color-scheme`, then the background color of `<body>` or `<html>`. A
page that sets `color-scheme: light` stays light when the reader's system is
dark. Setting `color-scheme: light dark` on `:root` follows the reader's
`prefers-color-scheme` so system colors such as `Canvas` and `CanvasText`
adapt. For explicit color palettes, define both
themes:

```css
:root {
  --background: #ffffff;
  --foreground: #1b1f1d;
}

@media (prefers-color-scheme: dark) {
  :root {
    --background: #141615;
    --foreground: #e8ebe9;
  }
}
```

## Theme controls and cell outputs {#theme-placed-cells-and-outputs}

marimo renders outputs inside a shadow root. Set `--marimo-cell-*` custom
properties on `<marimo-cell>`, `<marimo-output>`, or any ancestor to align
rendered outputs with the page:

```css
.report {
  --marimo-cell-font: var(--text-font);
  --marimo-cell-background: transparent;
  --marimo-cell-foreground: var(--foreground);
  --marimo-cell-border-color: var(--border);
  --marimo-cell-accent: var(--primary);
  --marimo-cell-radius: 0.5rem;
}
```

| Custom property                                                                       | Controls                                                       |
| ------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| `--marimo-cell-font`, `--marimo-cell-heading-font`                                    | Body and heading fonts                                         |
| `--marimo-cell-foreground`, `--marimo-cell-background`                                | Text and background (borders and muted tones derive from them) |
| `--marimo-cell-surface`                                                               | Card and popover surfaces inside rendered outputs              |
| `--marimo-cell-accent`, `--marimo-cell-accent-foreground`                             | Links, selected options, slider fills, and contrast text       |
| `--marimo-cell-border-color`, `--marimo-cell-muted`, `--marimo-cell-muted-foreground` | Explicit border and muted surface or text colors               |
| `--marimo-cell-radius`                                                                | Corner radius                                                  |
| `--marimo-cell-content-width`, `--marimo-cell-font-size`                              | Output content width and base font size                        |

Without `--marimo-cell-accent`, controls inherit the foreground color and links
keep marimo's default link color. Output text defaults to `1rem`. Set
`--marimo-cell-font-size: 1em` to scale output text with its container (as the
Reveal.js starter does for slides).

## Style loading, error, and disabled states

Studio's built-in host rules have zero CSS specificity, so any selector you
write overrides them. Each host sets `data-state` (`connecting`, `loading`,
`updating`, `ready`, `missing`, or `error`) and `aria-busy="true"` while waiting.
Reserve space for charts to prevent layout shifts and dim hosts during reruns:

```css
marimo-output[value="revenue_chart"] {
  display: block;
  min-height: 24rem;
}

[data-state="updating"] {
  opacity: 0.6;
  transition: opacity 150ms;
}

[data-freshness="outdated"]:not([data-state="updating"]) {
  outline: 1px dashed currentColor;
}
```

`data-freshness="outdated"` marks a result whose cell was edited, or whose inputs
changed, since it ran. [Freshness](../reference/projections.md#freshness) lists
the reasons.

Error and console blocks expose `[data-marimo-cell-error]`,
`[data-marimo-output-error]`, and `[data-marimo-cell-console]`. Controls that
cannot accept updates carry `aria-disabled="true"` and
`[data-marimo-controls-unavailable]`. Render hosts expose `::part()` hooks for
`toolbar`, `open`, `download`, `problems`, and `content`:

```css
marimo-output[render]::part(toolbar) {
  font: 0.8125rem/1.4 var(--text-font);
}
```

See [Hosts, states, and events](../reference/projections.md) for all host
attributes and states.

## Use the HTML starter helpers

The HTML starter loads a pinned [UnoCSS](https://unocss.dev/) runtime and the
[Iconify Icon](https://iconify.design/docs/iconify-icon/) web component from
jsDelivr for utility classes and icons without a bundler:

```html
<section class="grid gap-6 md:grid-cols-2">
  <article class="rounded-lg border border-[var(--border)] p-6">
    <marimo-output value="revenue_chart"></marimo-output>
  </article>
</section>

<button type="button" class="inline-flex items-center gap-2">
  <iconify-icon inline icon="lucide:download" aria-hidden="true"></iconify-icon>
  Download
</button>
```

Studio's view content security policy allows `https:` scripts, connections, and
inline styles under `open`, `serve`, and exports. If your own web server adds a
stricter header in front of an export, allow jsDelivr in `script-src`, the
Iconify API in `connect-src`, and `'unsafe-inline'` in `style-src`.
