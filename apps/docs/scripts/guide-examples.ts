// Run the examples of "Display outputs and variables" and "Read and transform
// values" as a reader copies them: the notebook in the first page's
// "Python behind the dashboard", one view per HTML example on that notebook,
// with the `view.toml` values and Python files the pages show, checked with
// `marimo-studio validate --level runtime`. A name that resolves to nothing
// on the notebook fails the build. The cache skips the run while the pages,
// the Studio package, and the marimo release stay the same.
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { mkdir, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const packageRoot = dirname(fileURLToPath(new URL("../package.json", import.meta.url)));
const repository = resolve(packageRoot, "../..");
const pages = ["docs/guide/view-pages.md", "docs/guide/values.md"];
const workRoot = join(packageRoot, ".vitepress", "cache", "guide-examples");
const stamp = join(packageRoot, ".vitepress", "cache", "guide-examples.sha256");

interface Block {
  readonly language: string;
  readonly text: string;
}

const blocks = (markdown: string): Array<Block> =>
  [...markdown.matchAll(/^```(\w+)[^\n]*\n([\s\S]*?)^```$/gm)].map((match) => ({
    language: match[1] ?? "",
    text: match[2] ?? "",
  }));

/** The `[values.NAME]` tables of `toml`, by name, and the lines before the first table. */
const tables = (toml: string) => {
  const [head = "", ...rest] = toml.split(/^(?=\[)/m);
  const values = new Map<string, string>();
  for (const table of rest) {
    const name = /^\[values\.([\w-]+)\]/.exec(table)?.[1];
    if (name !== undefined) {
      values.set(name, table.trimEnd());
    }
  }
  return { head: head.startsWith("[") ? "" : head.trimEnd(), values };
};

const studioCommand = (args: ReadonlyArray<string>) =>
  new Promise<void>((done, fail) => {
    const { VIRTUAL_ENV: _environment, ...environment } = process.env;
    const child = spawn("uv", ["run", "--frozen", "marimo-studio", ...args], {
      cwd: repository,
      env: { ...environment, NO_COLOR: "1", XDG_STATE_HOME: join(workRoot, "state") },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let output = "";
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => (output += chunk));
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => (output += chunk));
    child.once("error", fail);
    child.once("close", (code) =>
      code === 0
        ? done()
        : fail(
            new Error(
              `marimo-studio ${args.slice(0, 2).join(" ")} exited with ${code}.\n${output}`,
            ),
          ),
    );
  });

const sources = await Promise.all(pages.map((page) => readFile(join(repository, page), "utf8")));
// SAFETY: the root package manifest pins marimo by this field.
// oxlint-disable-next-line typescript/no-unsafe-type-assertion
const workspace = JSON.parse(await readFile(join(repository, "package.json"), "utf8")) as {
  readonly marimo: { readonly version: string };
};
const studio = join(repository, "packages", "marimo-studio", "src");
const hash = createHash("sha256").update(workspace.marimo.version);
for (const source of sources) {
  hash.update(source);
}
for (const entry of await readdir(studio, { recursive: true, withFileTypes: true })) {
  if (entry.isFile() && entry.name.endsWith(".py")) {
    hash.update(await readFile(join(entry.parentPath, entry.name)));
  }
}
const key = hash.digest("hex");
if (existsSync(stamp) && (await readFile(stamp, "utf8")) === key) {
  console.log("guide examples: current");
  process.exit(0);
}

const all = sources.flatMap(blocks);
const notebookSource = all.find(
  (block) => block.language === "python" && block.text.startsWith("# /// script"),
);
if (notebookSource === undefined) {
  throw new Error(`${pages[0]} shows no complete notebook with a script header.`);
}
const files = all.flatMap((block) => {
  const name = /^# ([\w-]+\.py)\n/.exec(block.text)?.[1];
  return block.language === "python" && name !== undefined ? [{ name, text: block.text }] : [];
});
const manifests = all
  .filter((block) => block.language === "toml")
  .map((block) => tables(block.text));
const head = manifests.find((manifest) => manifest.head.includes("schema = 2"))?.head;
if (head === undefined) {
  throw new Error(`${pages[1]} shows no complete view.toml.`);
}
const values = new Map(manifests.flatMap((manifest) => [...manifest.values]));
// A render host needs a render project of its own, which these pages do not build.
const examples = all.filter(
  (block) => block.language === "html" && !block.text.includes("render="),
);

await rm(workRoot, { recursive: true, force: true });
await mkdir(workRoot, { recursive: true });
const notebook = join(workRoot, "analysis.py");
const views = examples.map((_, index) => `example-${index + 1}`);
// The notebook names its views the way `view create` would, without pinning
// a Studio release that the run's environment cannot install.
await writeFile(
  notebook,
  notebookSource.text.replace(
    /^# \/\/\/$/m,
    `#\n# [tool.marimo-studio]\n# default = "${views[0]}"\n# ///`,
  ),
);
for (const [index, example] of examples.entries()) {
  const view = views[index] ?? "";
  const project = join(workRoot, "studio", "analysis", view);
  await mkdir(project, { recursive: true });
  const body = example.text.replaceAll(/^\s*<\/?main\b[^>]*>\s*$/gm, "");
  await writeFile(
    join(project, "index.html"),
    [
      "<!doctype html>",
      '<html lang="en">',
      `<head><meta charset="utf-8"><title>${view}</title></head>`,
      '<body><main id="app-shell">',
      body,
      "</main></body>",
      "</html>",
      "",
    ].join("\n"),
  );
  const declared = [...values].filter(([name]) => body.includes(`"${name}"`));
  await writeFile(
    join(project, "view.toml"),
    [head, ...declared.map(([, table]) => table), ""].join("\n\n"),
  );
  for (const file of files) {
    await writeFile(join(project, file.name), file.text);
  }
}
await studioCommand([
  "validate",
  "--target",
  notebook,
  "--level",
  "runtime",
  "--marimo",
  `uv run --no-project --with marimo==${workspace.marimo.version} --with-requirements ${JSON.stringify(notebook)} marimo`,
]);
await writeFile(stamp, key);
console.log(`guide examples: ${views.length} views validated against ${pages.join(" and ")}`);
