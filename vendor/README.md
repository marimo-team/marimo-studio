# marimo host protocol

Studio uses the TypeScript package `@marimo-team/host-protocol` built from
the marimo commit pinned in [package.json](../package.json) under
`marimo.revision`. Workspace packages import that build through
`file:../../vendor/host-protocol`.

[Workspace setup](../development_docs/README.md#install-the-workspace)
builds the package here. To refresh it after changing the pin, run
`node scripts/setup.ts upstream` at the repository root. The script uses
marimo’s lockfile and requires the pnpm version in marimo’s `packageManager`
field. It reuses an existing build for the same commit.

See [upstream integration](../development_docs/upstream.md#when-marimo-publishes-its-npm-packages)
for the switch to a published package.
