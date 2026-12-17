# Pinned npm package

This directory holds `@marimo-team/host-protocol`, built from the marimo
commit that `marimo.revision` in the root [`package.json`](../package.json)
names. Workspace packages depend on it through a
`file:../../vendor/host-protocol` specifier.

`pnpm bootstrap` fills it by running `node scripts/setup.ts upstream`, which
fetches the commit into `.cache/marimo` and builds the package with marimo's
lockfile. Your pnpm must match the version marimo's `packageManager` names.
The script reuses builds of the pinned commit. Version control ignores the
prepared package in this directory.

[Upstream relationship](../development_docs/upstream.md#when-marimo-publishes-its-npm-packages) lists
the changes that replace this directory once marimo publishes the package.
