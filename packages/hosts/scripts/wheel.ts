/**
 * Download the marimo wheel a `browser` page's worker installs into the
 * browser assets' `wheels/`: `marimo-base` from PyPI at the version of
 * `@marimo-team/frontend`. `marimo-base` is the release without the editor
 * frontend, the wheel marimo's own in-browser runtime installs.
 *
 * `wheels/marimo.json` names the wheel, its marimo version, and the Pyodide
 * distribution that release's frontend loads, at the CDN marimo's own frontend
 * loads it from. The Pyodide version comes from
 * `@marimo-team/frontend`. The browser build
 * empties the asset directory, so this runs after it.
 *
 * @module
 */
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../..", import.meta.url));
const output = join(
  root,
  "packages",
  "marimo-studio",
  "src",
  "marimo_studio",
  "_static",
  "browser",
  "wheels",
);

const installed = new URL("../node_modules/@marimo-team/frontend/package.json", import.meta.url);
// SAFETY: a package manifest is a JSON object, and Pyodide's version is checked below.
// oxlint-disable-next-line typescript/no-unsafe-type-assertion
const { version, dependencies } = JSON.parse(readFileSync(installed, "utf8")) as {
  readonly version: string;
  readonly dependencies: Readonly<Record<string, string>>;
};
const pyodide = dependencies["pyodide"];
if (pyodide === undefined || !/^\d+\.\d+\.\d+$/.test(pyodide)) {
  throw new Error(`@marimo-team/frontend ${version} pins no exact Pyodide version.`);
}

interface Release {
  readonly urls: ReadonlyArray<{
    readonly filename: string;
    readonly url: string;
    readonly digests: { readonly sha256: string };
  }>;
}

const answer = await fetch(`https://pypi.org/pypi/marimo-base/${version}/json`);
if (!answer.ok) {
  throw new Error(`PyPI has no marimo-base ${version}: ${answer.status}.`);
}
// SAFETY: PyPI's JSON API answers a release with its files in `urls`.
// oxlint-disable-next-line typescript/no-unsafe-type-assertion
const release = (await answer.json()) as Release;
const [file, ...others] = release.urls.filter(({ filename }) =>
  filename.endsWith("-py3-none-any.whl"),
);
if (file === undefined || others.length > 0) {
  throw new Error(`marimo-base ${version} has ${release.urls.length} files and no single wheel.`);
}
const download = await fetch(file.url);
if (!download.ok) {
  throw new Error(`Downloading ${file.url} failed: ${download.status}.`);
}
const bytes = new Uint8Array(await download.arrayBuffer());
if (createHash("sha256").update(bytes).digest("hex") !== file.digests.sha256) {
  throw new Error(`${file.filename} does not match the SHA-256 PyPI lists for it.`);
}

rmSync(output, { recursive: true, force: true });
mkdirSync(output, { recursive: true });
writeFileSync(join(output, file.filename), bytes);
const record = {
  version,
  wheel: file.filename,
  pyodide: `https://cdn.jsdelivr.net/pyodide/v${pyodide}/full/`,
};
writeFileSync(join(output, "marimo.json"), `${JSON.stringify(record, null, 2)}\n`);
console.log(`Downloaded ${file.filename} for Pyodide ${pyodide}.`);
