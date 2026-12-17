"""List the built-in React starters."""

from marimo_studio._providers.builtin.deno_react.starters.default import (
    starter as default,
)
from marimo_studio._providers.builtin.deno_react.starters.reveal import (
    starter as reveal,
)

STARTERS = (default, reveal)
