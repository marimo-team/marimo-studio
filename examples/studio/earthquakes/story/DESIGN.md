---
version: alpha
name: Earthquake Watch
description: A Pacific-centered map of the USGS earthquake feed for 22–29 January 2024.
colors:
  canvas: "#111c26"
  land: "#384c58"
  ocean: "#162733"
  on-surface: "#f9f7ef"
  muted: "#b6c3cc"
  primary: "#ffcf82"
  epicenter: "#ffbc63"
typography:
  display:
    fontFamily: Hedvig Letters Serif
    fontWeight: 400
    lineHeight: 1.04
    letterSpacing: -0.036em
  body:
    fontFamily: Hedvig Letters Sans
    fontWeight: 400
    lineHeight: 1.55
---

## Map

Keep the Pacific in the center so readers can trace the arc of epicenters
along both shores. Use the same projection and coastlines throughout the
story. Label the places named in each passage. Gold circles mark epicenters.
Their size represents magnitude except in the felt reports section, where
it represents the number of reports.

## Reading order

Show the opening question and map together. On wide screens, the text
scrolls beside the map. On phones, the map stays above the text. Switch
the plotted selection when the next passage reaches the middle of the
reading area.

Place the selected event link and report count below the map. Keep them
visible when the pointer leaves a circle so the reader can open the record.
Keyboard readers focus the map and step through its events from west to east
with the arrow keys.
The notebook summary and links to the other views follow the last passage.

## Type

Use [Hedvig Letters Serif](https://fontsource.org/fonts/hedvig-letters-serif)
for titles and [Hedvig Letters Sans](https://fontsource.org/fonts/hedvig-letters-sans)
for prose, map labels, and counts. Use tabular figures for numbers that change
as the reader explores the map.
