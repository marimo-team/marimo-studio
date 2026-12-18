# Contributing

Marimo Studio accepts focused changes that keep its ownership split with
marimo: marimo owns the notebook, its runtime, and its results, and Studio
owns view projects, builds, the gateway, the page runtime, and the shell.

## Before you start

- Read [README.md](README.md) for the product model.
- Read the [contributor guide](development_docs/README.md) and
  [architecture](development_docs/architecture.md) before changing lifecycle
  or ownership.
- Report suspected vulnerabilities through [SECURITY.md](SECURITY.md).

## Set up

The repository uses Python, `uv`, Node.js, pnpm, Deno, Chromium, and
[pixi](https://pixi.prefix.dev/). Their supported versions are declared in
`pyproject.toml`, `package.json`, `pixi.toml`, and the lockfiles. Install uv,
Node.js 26, and pixi first. Node.js 26 ships without Corepack, so install it,
then enable the pnpm version that `package.json` pins:

```sh
npm install --global corepack  # Install the package manager launcher
corepack enable pnpm           # Use the pnpm version pinned by this repo
pnpm bootstrap                 # Prepare the workspace and browser assets
```

Use focused package tests while working. Run the repository gates before asking
for review:

```sh
pnpm check    # Run lint, type checks, and tests
pnpm package  # Build and verify the Python distributions
```

For gateway, upstream, capability, or render changes, also run the live
profile against the pinned marimo host. For public documentation changes,
build the site:

```sh
node scripts/test-python.ts --profile live  # Test against a running marimo host
pnpm docs:build                             # Export examples and check the site
```

## Keep changes inside the owning boundary

- Studio reaches marimo only over the host protocol. Imports from `marimo`
  fail the lint.
- View providers describe source and build browser files. Studio owns
  validation, publication, grants, and workspace state.
- Wire shapes belong in `packages/protocol`. Regenerate the Python models
  with `pnpm protocol:generate`.
- Public behavior needs a contract test through the Python API, CLI, HTTP
  route, stream, file, package, or browser boundary that users depend on.

Read [Frontend development](development_docs/frontend.md) for browser changes and
[Release workflow](development_docs/releasing.md) for distribution changes.

## Pull requests

- Keep the diff tied to one product or ownership goal.
- Include tests for supported behavior and distinct failure boundaries.
- Update public docs when commands, configuration, APIs, or user workflows
  change.
- List skipped validation commands and the reason.
- Let repository formatters and checks own mechanical output.

First-time contributors may be asked to sign the [marimo contributor license
agreement](https://marimo.io/cla).

## Releases

See [Releases](RELEASING.md) for the release PR workflow.
