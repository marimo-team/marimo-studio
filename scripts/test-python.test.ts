import { Option } from "effect";
import { expect, test } from "vite-plus/test";

import { pytestCommand } from "./test-python.ts";

const options = { python: Option.none(), parallel: false, pytest: [] } as const;

test("the standard profile leaves out tests that need tools beyond uv", () => {
  expect(pytestCommand({ ...options, profile: "standard", pytest: ["-x"] })).toEqual([
    "uv",
    "run",
    "pytest",
    "-m",
    "not native_process and not deno and not pixi and not marimo_host",
    "-x",
  ]);
});

test("the complete profile runs every test under pixi with loadgroup scheduling", () => {
  expect(pytestCommand({ ...options, profile: "all", parallel: true })).toEqual([
    "pixi",
    "run",
    "--locked",
    "uv",
    "run",
    "pytest",
    "-n",
    "auto",
    "--maxprocesses=8",
    "--dist",
    "loadgroup",
  ]);
});

test("parallel Deno tests stay on the worker that owns their download cache", () => {
  const command = pytestCommand({ ...options, profile: "deno", parallel: true });
  expect(command[command.indexOf("--dist") + 1]).toBe("loadgroup");
});

test("an explicit Python runs the profile's dependency group in a frozen environment", () => {
  expect(pytestCommand({ ...options, profile: "deno", python: Option.some("3.13") })).toEqual([
    "uv",
    "run",
    "--frozen",
    "--isolated",
    "--no-dev",
    "--group",
    "test-deno",
    "--python",
    "3.13",
    "pytest",
    "-m",
    "deno",
  ]);
});
