#import "marimo.typ": marimo_cell, marimo_output, marimo_region, marimo_value

= Medals report

#marimo_region("metrics.total", label: "Total medals")[
  Total medals: #marimo_value("metrics.total", default: 0)
]

Edition #marimo_value("edition", default: 0)

#marimo_output("figure", width: 60%)

#marimo_cell("sketch", width: 40%)
