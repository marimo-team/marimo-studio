import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import picomatch from "picomatch";
import { test } from "vite-plus/test";
import { parse } from "yaml";

// Filter entries nest lists through YAML aliases.
type Patterns = string | Array<Patterns>;

const filters: Readonly<Record<string, Patterns>> = parse(
  await readFile(new URL("../../filters.yml", import.meta.url), "utf8"),
);
const flatten = (patterns: Patterns): ReadonlyArray<string> =>
  Array.isArray(patterns) ? patterns.flatMap(flatten) : [patterns];

// paths-filter applies its locked picomatch with dotfiles and the some-with-excludes
// predicate. The root catalog pins the same picomatch version.
const matches = (name: string, path: string): boolean => {
  const patterns = flatten(filters[name]);
  return picomatch(
    patterns.filter((pattern) => !pattern.startsWith("!")),
    {
      dot: true,
      ignore: patterns
        .filter((pattern) => pattern.startsWith("!"))
        .map((pattern) => pattern.slice(1)),
    },
  )(path);
};

test("process, filesystem, and dependency changes run platform contracts on the pull request", () => {
  for (const path of [
    "packages/marimo-studio/src/marimo_studio/_filesystem/_windows.py",
    "packages/marimo-studio/src/marimo_studio/_processes/provider_runner.py",
    "packages/marimo-studio/src/marimo_studio/_providers/host/registry.py",
    "packages/marimo-studio/src/marimo_studio/_providers/builtin/_deno/runtime.py",
    "packages/marimo-studio/src/marimo_studio/_workspace_api/watcher.py",
    "uv.lock",
    "pnpm-lock.yaml",
    ".github/workflows/platforms.yml",
  ]) {
    assert.equal(matches("platform_sensitive", path), true, path);
  }
});

test("platform workflow changes own every platform contract", () => {
  assert.equal(matches("platform_control", ".github/workflows/platforms.yml"), true);
  assert.equal(matches("platform_control", ".github/workflows/pages.yml"), false);
});

test("publication script changes run their command-boundary tests", () => {
  assert.equal(matches("frontend_contracts", "scripts/release.ts"), true);
});

test("workspace package changes run the frontend contracts and the package candidate", () => {
  for (const path of [
    "packages/brand/src/Mark.ts",
    "packages/hosts/src/Session.ts",
    "packages/notebook/src/Client.ts",
    "packages/outputs/bundle/renderer.tsx",
  ]) {
    assert.equal(matches("frontend_contracts", path), true, path);
    assert.equal(matches("distribution", path), true, path);
  }
});

test("scripts package changes run its tests and the package candidate", () => {
  for (const path of ["scripts/package.ts", "scripts/lib/Process.ts", "scripts/package.json"]) {
    assert.equal(matches("frontend_contracts", path), true, path);
    assert.equal(matches("distribution", path), true, path);
  }
});

test("the packaged example runs the jobs that export, open, and ship it", () => {
  for (const path of [
    "examples/multi-notebook/lab.py",
    "examples/multi-notebook/views/compare/index.html",
  ]) {
    for (const name of ["python_contracts", "frontend_contracts", "distribution", "docs_site"]) {
      assert.equal(matches(name, path), true, `${name} ${path}`);
    }
  }
  assert.equal(matches("python_contracts", "examples/athletes.py"), false);
});

test("portable product changes defer platform contracts until after merge", () => {
  for (const path of [
    "packages/marimo-studio/src/marimo_studio/_views/projections/resolution.py",
    "packages/marimo-studio/src/marimo_studio/_providers/builtin/deno_react/build.py",
    "packages/presentation/src/composition.ts",
    "docs/guide/views.md",
  ]) {
    assert.equal(matches("platform_sensitive", path), false, path);
  }
});

test("documentation and example changes build the complete site on the pull request", () => {
  for (const path of [
    "docs/guide/views.md",
    "apps/docs/examples.ts",
    "packages/brand/pictures/page.png",
    "examples/athletes.py",
    "examples/studio/athletes/overview/index.html",
    ".github/workflows/pages.yml",
  ]) {
    assert.equal(matches("docs_site", path), true, path);
  }
  assert.equal(
    matches(
      "docs_site",
      "packages/marimo-studio/src/marimo_studio/_views/projections/resolution.py",
    ),
    false,
  );
  assert.equal(
    matches("pages", "packages/marimo-studio/src/marimo_studio/_views/projections/resolution.py"),
    true,
  );
});
