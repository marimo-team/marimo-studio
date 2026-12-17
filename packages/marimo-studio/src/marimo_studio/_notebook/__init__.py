"""Describe saved notebook structure and what a run of it produces.

Static inspection turns notebook source into source-derived cell identities,
names, locations, definitions, references, and dependency relationships
without running cell bodies. Views, projections, validation, and agents use
that model to name and select cells. A `LiveNotebookRunner` reports what the
same cells produced on a marimo host, by those identities.
"""
