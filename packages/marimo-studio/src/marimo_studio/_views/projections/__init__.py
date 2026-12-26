"""Connect authored page elements to notebook cells, outputs, and values.

Frontend source requests notebook results through ``<marimo-cell>``,
``<marimo-output>``, and ``mo-value`` hosts. This package resolves each target
to one saved cell or variable, an optional nested value path, and the upstream
cells Marimo must run first. Custom layouts can therefore retain native
notebook computation and output while controlling where each result appears.

Invalid static declarations produce source diagnostics with the location of
the element in the view's source.
"""
