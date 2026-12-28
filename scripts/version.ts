#!/usr/bin/env node

// This file imports Node.js builtins alone. The org release tooling runs it in a
// disposable checkout that has no node_modules.
import { execFileSync } from "node:child_process";

const USAGE = `Usage: node scripts/version.ts
       node scripts/version.ts set <X.Y.Z>`;

const stable = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;

const uv = (args: ReadonlyArray<string>): string =>
  execFileSync("uv", ["version", "--package", "marimo-studio", ...args], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "inherit"],
  }).trim();

/** The release manifest, `{"version": "X.Y.Z"}`, read without installing the project. */
const manifest = (): string => JSON.stringify({ version: uv(["--frozen", "--short"]) });

const [command, version, ...rest] = process.argv.slice(2);
if (command === undefined) {
  process.stdout.write(`${manifest()}\n`);
} else if (
  command === "set" &&
  version !== undefined &&
  stable.test(version) &&
  rest.length === 0
) {
  // Sets the version in packages/marimo-studio/pyproject.toml and uv.lock.
  uv(["--no-sync", version]);
  process.stdout.write(`${manifest()}\n`);
} else {
  process.stderr.write(`${USAGE}\n`);
  process.exitCode = 2;
}
