/**
 * Format the workspace, or check its formatting, lint, architecture, and
 * types. Run it through `pnpm format`, `pnpm lint`, and `pnpm typecheck`,
 * which put the workspace's `effect-tsgo` on `PATH`. It runs vite-plus with
 * the Effect language service, so type checks and lint report the Effect
 * diagnostics that `tsconfig.json` configures.
 *
 * @module
 */
import { Effect } from "effect";
import { Command } from "effect/cli";

import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import * as Protocol from "./protocol.ts";

const python = ["packages/marimo-studio", "packages/hosts/src/internal/browser", "protocols"];
// The React, Svelte, and Notebook Kit providers run their TypeScript on Deno.
const providers = ["_deno", "deno_obsnotebook", "deno_react", "deno_svelte"].map(
  (name) => `packages/marimo-studio/src/marimo_studio/_providers/builtin/${name}`,
);
const deno = (...args: ReadonlyArray<string>) =>
  Process.run("uv", ["run", "--frozen", "deno", ...args]);
const uv = (...args: ReadonlyArray<string>) => Process.run("uv", ["run", ...args]);
const vp = (...args: ReadonlyArray<string>) => Process.run("effect-tsgo", ["vp", ...args]);

const format = Effect.gen(function* () {
  yield* uv("ruff", "format", ...python);
  yield* vp("fmt");
  yield* deno("fmt", ...providers);
});

const lint = Effect.gen(function* () {
  yield* uv("ruff", "format", "--check", ...python);
  yield* uv("ruff", "check", ...python);
  yield* vp("fmt", "--check");
  yield* vp("lint");
  yield* deno("fmt", "--check", ...providers);
  yield* deno("lint", "--rules-exclude=no-import-prefix", ...providers);
  yield* uv("python", "packages/marimo-studio/scripts/check_architecture.py");
  yield* vp("test", "run", ".github/actions/pr-validation");
  // actionlint does not know the `queue` key of GitHub's concurrency groups.
  yield* Process.run("uvx", [
    "--from",
    "actionlint-py==1.7.12.24",
    "actionlint",
    "-ignore",
    'unexpected key "queue" for "concurrency" section',
  ]);
  yield* Protocol.check;
});

const typecheck = Effect.gen(function* () {
  yield* uv("ty", "check");
  yield* uv("pyrefly", "check");
  yield* uv("basedpyright", "--level", "error");
  yield* vp("check", "--no-fmt", "--no-lint");
  yield* vp("run", "--filter", "@marimo-studio/*", "typecheck");
  // marimo's frontend compiler, from the checkout the renderer bundle imports.
  yield* Process.run(".cache/marimo/node_modules/.bin/tsgo", [
    "-p",
    "packages/outputs/bundle/tsconfig.json",
  ]);
});

export const command = Command.make("check").pipe(
  Command.withDescription("Format the workspace, or check its sources."),
  Command.withSubcommands([
    Command.make("format", {}, () => format).pipe(
      Command.withDescription("Format Python, TypeScript, and the Deno provider sources."),
    ),
    Command.make("lint", {}, () => lint).pipe(
      Command.withDescription(
        "Check formatting, lint rules, the Python architecture, workflows, and the protocol models.",
      ),
    ),
    Command.make("typecheck", {}, () => typecheck).pipe(
      Command.withDescription("Type-check Python and TypeScript sources."),
    ),
  ]),
);

if (import.meta.main) {
  Node.main(command);
}
