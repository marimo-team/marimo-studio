# HTML starter instructions

Follow the `marimo-studio` skill for notebook ownership, projection selection,
view lifecycle, and validation. This file covers the single-document project
supplied by this starter.

## Project intent

Tell the story of the pinned US Geological Survey (USGS) feed for
22–29 January 2024. Keep the map in view as the reader scrolls through
all earthquakes, magnitude 5 and above, felt reports, and tsunami flags.
Check the event IDs, places, dates, magnitudes, and report counts in the
prose whenever the notebook changes its source week.

[Observable Plot](https://observablehq.com/plot/) draws the map.
[World Atlas](https://github.com/topojson/world-atlas) supplies the coastlines,
which [TopoJSON Client](https://github.com/topojson/topojson-client) decodes
for Plot. The page loads these packages and the Hedvig Letters fonts from
jsDelivr. Keep their versions pinned in `index.html`.

## Use the supplied Studio integration

`index.html` observes the complete `events` table and mounts the notebook's
`weekly_conclusion` cell. The four story filters remain local to the page.
Keep the `mo-value` host in authored HTML so Studio can inspect and authorize
the selector, and follow the value with the `marimo-studio` module. `follow`
calls its listener with the value's state now and after each change. The host
and the listener share one read.

```html
<span id="events-data" hidden mo-value="events"></span>
```

```js
import { connect } from "marimo-studio";

const notebook = await connect();
notebook.follow("events", ({ status, value }) => {
  if (status === "ready") readEvents(value);
});
```

Eager dataframes arrive as a shared Flechette `Table`. Use
[https://github.com/uwdata/flechette](https://github.com/uwdata/flechette) as
the table API reference. Treat the table as immutable. Keep data columnar with
`getChild()`, `select()`, and `toColumns()`. Call `toArray()` when browser code
needs row objects.

## Add dependencies

Import browser-ready ESM modules at the top of the module script. Prefer a
versioned URL for maintained project source:

```js
import * as d3 from "https://cdn.jsdelivr.net/npm/d3@7/+esm";
```

Choose the URL form that matches the dependency source:

- Latest npm release for deliberate experiments:
  `import * as d3 from "https://cdn.jsdelivr.net/npm/d3/+esm";`
- Versioned npm package:
  `import * as d3 from "https://cdn.jsdelivr.net/npm/d3@7/+esm";`
- Concise statistical charts:
  `import * as Plot from "https://cdn.jsdelivr.net/npm/@observablehq/plot@0.6/+esm";`
- Tabular transformation:
  `import * as aq from "https://cdn.jsdelivr.net/npm/arquero@8/+esm";`
- Modular charting from an exported package subpath:
  `import * as echarts from "https://cdn.jsdelivr.net/npm/echarts@6/core/+esm";`
- CSV parsing from JSR through esm.sh:
  `import { parse as parseCsv } from "https://esm.sh/jsr/@std/csv";`

Remote modules require browser network access and a hosting content security
policy that allows the selected CDN. Keep all dependency origins explicit and
prefer versioned imports when the same source must rebuild consistently.

## Work within the HTML project

- Keep document structure, styles, and browser behavior in `index.html`.
- Keep projection hosts inside `#app-shell`.
- Inline project-owned CSS, JavaScript, images, and fonts with the document.
  External HTTP URLs and `data:` URLs remain available.
- Use browser APIs for focused interaction. Choose the React or Svelte starter
  when the page needs a component build and a multi-file application source.

Studio publishes this file directly after validating its HTML and projection
hosts. Treat the built document as the acceptance boundary for the page.

## Visual direction

Keep the presentation calm and focused on the data. Use the current view CSS
as the visual baseline: restrained headings, readable labels, neutral surfaces,
fine borders, and color for selection or analytical meaning. Preserve the
view's distinct audience and interaction model. Check phone, tablet, desktop,
and short landscape layouts, including populated controls and long values.
