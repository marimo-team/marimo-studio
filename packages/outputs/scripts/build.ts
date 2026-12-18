/**
 * Bundle Studio's renderer with the pinned marimo frontend (Apache-2.0)
 * in `.cache/marimo` and write the result to `dist/renderer/`.
 *
 * `pnpm bootstrap` prepares the checkout and its frontend
 * dependencies. `dist/renderer/source.json` records the marimo revision.
 *
 * @module
 */
import { execFileSync } from "node:child_process";
import { access, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite-plus";

const project = fileURLToPath(new URL("..", import.meta.url));
const checkout = join(project, "..", "..", ".cache", "marimo");
const frontend = join(checkout, "frontend");
const outDir = join(project, "dist", "renderer");

await access(join(frontend, "node_modules")).catch(() => {
  throw new Error(`${frontend} has no dependencies. Run \`pnpm bootstrap\`.`);
});

// marimo's PostCSS config scopes every rule under `.marimo` when this is set,
// so the stylesheet styles only marimo's own subtrees in the page document.
process.env.VITE_MARIMO_ISLANDS = "true";
process.env.NODE_ENV = "production";
await build({
  configFile: false,
  root: frontend,
  // Chunks and assets load relative to the module that references them.
  base: "./",
  publicDir: false,
  logLevel: "warn",
  cacheDir: join(project, "node_modules", ".cache", "renderer"),
  resolve: {
    tsconfigPaths: true,
    alias: { "@": join(frontend, "src") },
    dedupe: ["react", "react-dom", "jotai"],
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
    outDir,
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

const revision = execFileSync("git", ["-C", checkout, "rev-parse", "HEAD"], {
  encoding: "utf8",
}).trim();
await writeFile(join(outDir, "source.json"), `${JSON.stringify({ revision }, null, 2)}\n`);
console.log(`Built marimo's output renderer from ${revision}.`);
