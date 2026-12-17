/**
 * Bundle Studio's renderer with marimo's frontend (Apache-2.0) and write the
 * result to `dist/renderer/`.
 *
 * `@marimo-team/frontend` holds the frontend's modules, and
 * `@marimo-team/islands` the stylesheet marimo compiles from them, with every
 * rule under `.marimo`, so it styles only marimo's own subtrees in the page
 * document.
 *
 * @module
 */
import type { Plugin } from "vite";

import { realpathSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite-plus";

const project = fileURLToPath(new URL("..", import.meta.url));
const installed = (name: string) =>
  realpathSync(join(project, "node_modules", "@marimo-team", name));
const source = join(installed("frontend"), "src");

const EMPTY = "\0marimo-empty:";

/**
 * Leave out what outputs do not use: the styles that modules import, which the
 * compiled stylesheet holds, and the lists of AI models for marimo's editor.
 */
const outputsOnly: Plugin = {
  name: "marimo-studio-outputs-only",
  enforce: "pre",
  resolveId(id, importer) {
    if (id.startsWith("@marimo-team/llm-info/")) {
      return EMPTY + id.replace(/\?.*$/, "");
    }
    return importer?.startsWith(source) === true && id.endsWith(".css")
      ? `${EMPTY}styles`
      : undefined;
  },
  load(id) {
    if (!id.startsWith(EMPTY)) {
      return undefined;
    }
    return id.endsWith(".json") ? '{"models":[],"providers":[]}' : 'export default "";';
  },
};

/**
 * marimo scopes nested rules twice, as in `.marimo .markdown .marimo h1`, which
 * no output matches. Keep the first scope.
 */
const scopeOnce = {
  postcssPlugin: "marimo-studio-scope-once",
  Rule(rule: { selectors: Array<string> }) {
    const selectors = rule.selectors.map((selector) =>
      selector.startsWith(".marimo ")
        ? `.marimo ${selector.slice(".marimo ".length).replaceAll(/(?<=[^\s,(>+~]) \.marimo (?=\S)/g, " ")}`
        : selector,
    );
    if (selectors.join() !== rule.selectors.join()) {
      rule.selectors = selectors;
    }
  },
};

process.env.NODE_ENV = "production";
await build({
  configFile: false,
  root: project,
  // Chunks and assets load relative to the module that references them.
  base: "./",
  publicDir: false,
  logLevel: "warn",
  cacheDir: join(project, "node_modules", ".cache", "renderer"),
  plugins: [outputsOnly],
  css: { postcss: { plugins: [scopeOnce] } },
  // marimo's modules use the decorators TypeScript had before the standard ones.
  oxc: { decorator: { legacy: true } },
  resolve: {
    alias: [
      { find: "marimo.css", replacement: join(installed("islands"), "dist", "style.css") },
      { find: /^@\//, replacement: `${source}/` },
    ],
    dedupe: [
      "react",
      "react-dom",
      "jotai",
      "@marimo-team/client",
      "@marimo-team/marimo-api",
      "@marimo-team/smart-cells",
    ],
  },
  define: {
    "process.env.NODE_ENV": JSON.stringify("production"),
    "process.env.DEBUG": JSON.stringify(""),
    "process.env.LOG": JSON.stringify(""),
    "import.meta.env.VITE_MARIMO_ISLANDS": JSON.stringify("false"),
    "import.meta.env.VITE_MARIMO_VERSION": JSON.stringify("latest"),
    // marimo reads its notebook's file name from a `<marimo-filename>` element
    // when its modules load, and reads `MODE` only to allow that element to be
    // missing, as it is on a view page.
    "import.meta.env.MODE": JSON.stringify("test"),
  },
  worker: { format: "es" },
  build: {
    outDir: join(project, "dist", "renderer"),
    emptyOutDir: true,
    target: "es2022",
    // One stylesheet, which the adapter adopts into every output's shadow root.
    cssCodeSplit: false,
    modulePreload: false,
    manifest: "manifest.json",
    rolldownOptions: {
      input: { renderer: join(project, "bundle", "renderer.tsx") },
      preserveEntrySignatures: "exports-only",
      output: {
        entryFileNames: "[name].js",
        chunkFileNames: "chunks/[name]-[hash].js",
        assetFileNames: (asset) =>
          asset.names.some((name) => name.endsWith(".css"))
            ? "renderer.css"
            : "assets/[name]-[hash][extname]",
      },
      onwarn(warning, warn) {
        if (warning.code !== "MODULE_LEVEL_DIRECTIVE") {
          warn(warning);
        }
      },
    },
  },
});
