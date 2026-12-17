"""Validate saved notebook and view source.

Static checks inspect the notebook and each view's source and resolve every
projection against the notebook's cells and definitions. Runtime checks
compare projections with the cells, outputs, and values that one notebook run
reports through ``LiveNotebookRunner``. Validation rechecks source identity
after its checks, so a concurrent edit produces an explicit stale-source
failure.
"""
