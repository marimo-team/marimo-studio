/**
 * Download the marimo wheel a `browser` page's worker installs into the
 * browser assets' `wheels/`: `marimo-base` from PyPI at the version that
 * `marimo.version` in the root `package.json` names. `marimo-base` is the
 * release without the editor frontend, the wheel marimo's own in-browser
 * runtime installs.
 *
 * `wheels/marimo.json` names the wheel, its marimo version, and the Pyodide
 * distribution that release's frontend loads, at the CDN marimo's own frontend
 * loads it from. The Pyodide version comes from the release's checkout in
 * `.cache/marimo`, which `pnpm bootstrap` prepares. The browser build
 * empties the asset directory, so this runs after it.
 *
 * @module
 */
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../..", import.meta.url));
const checkout = join(root, ".cache", "marimo");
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

// SAFETY: the root package manifest pins marimo by this field.
// oxlint-disable-next-line typescript/no-unsafe-type-assertion
const manifest = JSON.parse(readFileSync(join(root, "package.json"), "utf8")) as {
  readonly marimo: { readonly version: string };
};
const version = manifest.marimo.version;
// SAFETY: a package manifest is a JSON object, and the version is checked below.
// oxlint-disable-next-line typescript/no-unsafe-type-assertion
const frontend = JSON.parse(readFileSync(join(checkout, "frontend", "package.json"), "utf8")) as {
  readonly dependencies?: Readonly<Record<string, string>>;
};
const pyodide = frontend.dependencies?.["pyodide"];
if (pyodide === undefined || !/^\d+\.\d+\.\d+$/.test(pyodide)) {
  throw new Error(`${checkout}/frontend/package.json pins no exact Pyodide version.`);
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
