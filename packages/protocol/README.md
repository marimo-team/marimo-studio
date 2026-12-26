# @marimo-studio/protocol

This package defines the requests, responses, and events that Studio’s
Python gateway and TypeScript clients exchange.

- [Studio](src/Studio.ts) extends [marimo’s host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host)
  with [operations for values, widgets, and Lens](../../protocols/studio/README.md).
- [Workspace](src/Workspace.ts) defines how the Studio editor
  [manages views and follows builds](../../protocols/workspace/README.md).

After changing a schema, run `pnpm protocol:generate` at the repository
root to update the Python bindings.
