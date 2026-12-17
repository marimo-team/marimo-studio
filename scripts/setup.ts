/**
 * Prepare the workspace.
 *
 * `setup upstream` prepares the pinned marimo checkout in `.cache/marimo` and
 * builds its protocol packages into `vendor/`. The workspace installs the
 * vendored packages, so this runs after
 * `pnpm install --filter @marimo-studio/scripts` and before the workspace
 * install. `setup` also installs pixi's system tools, the Python and pnpm
 * workspaces, the browser assets, and Chromium, which is what `pnpm bootstrap`
 * runs.
 *
 * @module
 */
import { Effect } from "effect";
import { Command } from "effect/cli";

import * as Marimo from "./lib/Marimo.ts";
import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";

const upstream = Marimo.prepare;

const workspace = Effect.gen(function* () {
  yield* Process.run("pixi", ["install", "--locked"]);
  yield* upstream;
  yield* Process.run("uv", ["sync", "--locked", "--reinstall-package", "marimo-studio"]);
  yield* Process.run("pnpm", ["install", "--frozen-lockfile"]);
  yield* Process.run("pnpm", ["run", "build"]);
  yield* Process.run("pnpm", ["--filter", "@marimo-studio/e2e", "install-browser"]);
});

export const command = Command.make("setup", {}, () => workspace).pipe(
  Command.withDescription(
    "Install system tools, the marimo checkout, both workspaces, browser assets, and Chromium.",
  ),
  Command.withSubcommands([
    Command.make("upstream", {}, () => upstream).pipe(
      Command.withDescription("Prepare the pinned marimo checkout and its vendored packages."),
    ),
  ]),
);

if (import.meta.main) {
  Node.main(command);
}
