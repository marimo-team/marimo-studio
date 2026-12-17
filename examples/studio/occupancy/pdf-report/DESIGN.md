---
version: alpha
name: Occupancy field report
description: An A4 facilities brief on room use, sensor conditions, and occupancy scoring.
colors:
  paper: "#ffffff"
  ink: "#1d2e29"
  slate: "#42554e"
  fog: "#505e59"
  rule: "#d6ddd8"
  signal: "#206d60"
typography:
  display: Newsreader Regular
  body: Inter
  metadata: Inter SemiBold
page:
  size: A4 portrait
  count: 3
  margin: 46pt
---

## Page system

Each sheet carries the room and scope above the title. The footer credits the
dataset and gives the page number. Align the text and tables to the same
46-point side margins. Use Newsreader for headings and key figures, Inter for
labels and data, and fine horizontal rules between sections.

## Data graphics

Page one pairs each day's occupied share with its hourly readings. Green
darkens as the share rises. Gray means all readings in the hour were vacant.
White means the selected scope contains no readings for that hour.

Page two compares the sensor means, plots daily mean carbon dioxide and lists
the daily register. Page three pairs the score formula with classification
counts. The threshold chart uses ink for accuracy, brown for precision and
green for recall. The table lists the errors farthest from the threshold.

## Workbench

The workbench uses the report's typefaces and ink colors. The scope control
and download link stay visible while the reader scrolls through the sheets.
At narrow widths the summary replaces the preview. The download still
contains the complete report for the selected scope.
