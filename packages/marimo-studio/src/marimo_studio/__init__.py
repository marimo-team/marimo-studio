"""Inspect saved notebooks without running them.

``inspect_notebook`` describes saved cells, names, dependencies, and source
locations.
``marimo_studio.authoring`` opens a saved notebook to create, build, and
inspect its named views.
"""

from marimo_studio._notebook.inspection import inspect_notebook
from marimo_studio._notebook.records import NotebookSpec

__all__ = [
    "NotebookSpec",
    "inspect_notebook",
]
