// Export every example view into `public/examples/<family>/<view>/` with
// `marimo-studio view export`, so the site embeds them as static pages.
//
// Exports run with the marimo release that `marimo.version` in the root
// `package.json` names, in an environment that also installs the notebook's PEP 723
// dependencies, and through `pixi run` so the LaTeX and Quarto providers find
// the repository's Tectonic and Quarto. The cache hashes the notebook, view
// project, Studio Python package, `uv.lock`, which names the marimo-export
// wheel, and marimo version. Views export concurrently, one per processor,
// starting with the views that record the most states.
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { cp, mkdir, readdir, readFile, rename, rm, stat, writeFile } from "node:fs/promises";
import { availableParallelism } from "node:os";
import { basename, dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parse } from "yaml";

import { documentationExampleFamilies } from "../examples.ts";

const packageRoot = dirname(fileURLToPath(new URL("../package.json", import.meta.url)));
const repository = resolve(packageRoot, "../..");
const destinationRoot = join(packageRoot, "public", "examples");
const stampRoot = join(packageRoot, ".vitepress", "cache", "examples");
const studioSource = join(repository, "packages", "marimo-studio", "src");

interface ExportResult {
  readonly schema: number;
  readonly view: string;
  readonly entrypoint: string;
  readonly files: number;
  readonly bytes: number;
}

const files = async (directory: string): Promise<Array<string>> => {
  const entries = await readdir(directory, { recursive: true, withFileTypes: true });
  return entries
    .filter((entry) => entry.isFile() && !entry.parentPath.split(/[\\/]/).includes("__pycache__"))
    .map((entry) => join(entry.parentPath, entry.name))
    .sort();
};

const digest = async (paths: ReadonlyArray<string>, seed: string): Promise<string> => {
  const hash = createHash("sha256").update(seed);
  for (const path of paths) {
    hash
      .update(relative(repository, path))
      .update("\0")
      .update(await readFile(path));
  }
  return hash.digest("hex");
};

const run = (command: string, args: ReadonlyArray<string>) =>
  new Promise<string>((resolveRun, reject) => {
    const { VIRTUAL_ENV: _environment, ...environment } = process.env;
    const child = spawn(command, args, {
      cwd: repository,
      env: { ...environment, NO_COLOR: "1" },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => (stdout += chunk));
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => (stderr += chunk));
    child.once("error", reject);
    child.once("close", (code) => {
      if (code === 0) {
        resolveRun(stdout);
      } else {
        const diagnostics = stderr
          .split("\n")
          .filter((line) => line.includes('"severity":"error"') || !line.startsWith("{"))
          .join("\n");
        reject(new Error(`${args.slice(0, 6).join(" ")} exited with ${code}.\n${diagnostics}`));
      }
    });
  });

interface ExportFamily {
  notebook: string;
  slug: string;
  views: ReadonlyArray<{ key: string }>;
}

const exportView = async (family: ExportFamily, viewKey: string, seed: string): Promise<void> => {
  const notebook = join(repository, family.notebook);
  const stem = family.notebook.replace(/^.*\//, "").replace(/\.py$/, "");
  const marimo = [
    "uv run --no-project",
    `--with marimo==${version}`,
    `--with-requirements ${JSON.stringify(notebook)}`,
    "marimo",
  ].join(" ");
  const name = `${family.slug}/${viewKey}`;
  const output = join(destinationRoot, family.slug, viewKey);
  const project = join(dirname(notebook), "studio", stem, viewKey);
  const key = await digest([notebook, ...(await files(project))], seed);
  const stamp = join(stampRoot, `${family.slug}-${viewKey}.sha256`);
  if (
    existsSync(join(output, "index.html")) &&
    existsSync(stamp) &&
    (await readFile(stamp, "utf8")) === key
  ) {
    console.log(`${name}: current`);
    return;
  }
  const started = performance.now();
  await mkdir(dirname(output), { recursive: true });
  const stdout = await run("pixi", [
    "run",
    "uv",
    "run",
    "--frozen",
    "marimo-studio",
    "view",
    "export",
    viewKey,
    "--target",
    notebook,
    "--output",
    output,
    "--force",
    "--marimo",
    marimo,
    "--record-timeout",
    "900",
    "--json",
  ]);
  // SAFETY: `view export --json` prints one ExportResult, schema 1.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  const result = JSON.parse(stdout) as ExportResult;
  if (
    result.schema !== 1 ||
    result.view !== viewKey ||
    resolve(result.entrypoint) !== join(output, "index.html")
  ) {
    throw new Error(`${name}: the export returned an unexpected result.`);
  }
  await mkdir(stampRoot, { recursive: true });
  await writeFile(stamp, key);
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  const megabytes = (result.bytes / 1024 / 1024).toFixed(1);
  console.log(`${name}: ${result.files} files, ${megabytes} MiB in ${seconds} s`);
};

/** How many states the plan in `states.yaml` records, or one without a plan. */
const stateCount = async (family: ExportFamily, viewKey: string): Promise<number> => {
  const notebook = join(repository, family.notebook);
  const plan = join(dirname(notebook), "studio", basename(notebook, ".py"), viewKey, "states.yaml");
  if (!existsSync(plan)) {
    return 1;
  }
  // SAFETY: the export validates the plan. This count only orders the views.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  const { states = {}, matrix } = parse(await readFile(plan, "utf8")) as {
    readonly states?: object;
    readonly matrix?: Readonly<Record<string, { readonly length: number }>>;
  };
  const combinations =
    matrix === undefined
      ? 0
      : Object.values(matrix).reduce((product, { length }) => product * length, 1);
  return Object.keys(states).length + combinations;
};

const isDirectory = async (path: string): Promise<boolean> => {
  try {
    return (await stat(path)).isDirectory();
  } catch {
    return false;
  }
};

// SAFETY: the root package manifest pins marimo by this field.
// oxlint-disable-next-line typescript/no-unsafe-type-assertion
const workspace = JSON.parse(await readFile(join(repository, "package.json"), "utf8")) as {
  readonly marimo: { readonly version: string };
};
const version = workspace.marimo.version;
const seed = await digest(
  [...(await files(studioSource)), join(repository, "uv.lock")],
  JSON.stringify([version]),
);
// Export the editable example shipped by `marimo-studio demo` in a private
// copy so notebook caches and build artifacts stay out of the Python package.
const demo = join(packageRoot, ".vitepress", "cache", "demo");
await rm(demo, { recursive: true, force: true });
await cp(join(studioSource, "marimo_studio", "_cli", "demo"), demo, { recursive: true });
await rename(join(demo, "analysis.py.in"), join(demo, "analysis.py"));
const families: ReadonlyArray<ExportFamily> = [
  ...documentationExampleFamilies,
  {
    slug: "demo",
    notebook: relative(repository, join(demo, "analysis.py")),
    views: [{ key: "dashboard" }],
  },
];
const started = performance.now();
const pending = (
  await Promise.all(
    families.flatMap((family) =>
      family.views.map(async ({ key }) => ({ family, key, states: await stateCount(family, key) })),
    ),
  )
).toSorted((left, right) => right.states - left.states);
// Let every view finish before reporting, so a failure leaves no export running.
const failures: Array<unknown> = [];
const exportPending = async (): Promise<void> => {
  for (let next = pending.shift(); next !== undefined; next = pending.shift()) {
    try {
      await exportView(next.family, next.key, seed);
    } catch (cause) {
      failures.push(cause);
    }
  }
};
await Promise.all(Array.from({ length: availableParallelism() }, exportPending));
if (failures.length > 0) {
  throw new AggregateError(failures, failures.map(String).join("\n"));
}

// Remove exports of families and views the catalog no longer lists.
const listed = new Map<string, ReadonlySet<string>>(
  families.map((family) => [family.slug, new Set<string>(family.views.map(({ key }) => key))]),
);
for (const slug of await readdir(destinationRoot)) {
  const views = listed.get(slug);
  if (!views) {
    await rm(join(destinationRoot, slug), { force: true, recursive: true });
    continue;
  }
  if (!(await isDirectory(join(destinationRoot, slug)))) {
    continue;
  }
  for (const key of await readdir(join(destinationRoot, slug))) {
    if (!views.has(key)) {
      await rm(join(destinationRoot, slug, key), { force: true, recursive: true });
    }
  }
}
console.log(
  `Exported the example views in ${((performance.now() - started) / 1000).toFixed(1)} s.`,
);
