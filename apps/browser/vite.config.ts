import { existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { defineConfig } from "vite-plus";

import { buildSources } from "./build-sources.ts";
import { pageTypes } from "./page-types.ts";

const packageRoot = import.meta.dirname;
const workspaceRoot = resolve(packageRoot, "../..");
// `packages/outputs` builds marimo's output renderer here, and the build copies
// it to `renderer/` beside the runtime, where the `marimo` adapter loads it.
const outputs = join(workspaceRoot, "packages", "outputs", "dist");
if (!existsSync(join(outputs, "renderer", "renderer.js"))) {
  throw new Error("Build marimo's output renderer first: `pnpm build`.");
}

// The page runtime loads on view origins, the shell on the Studio origin, and
// the dock in marimo's editor page, so each entry is its own build environment
// and shares no chunk with another. All write to one directory: `runtime`
// builds first and empties it.
const entries = ["runtime", "studio", "dock"] as const;

export default defineConfig({
  base: "./",
  publicDir: outputs,
  plugins: [
    buildSources({ root: workspaceRoot }),
    {
      ...pageTypes({
        source: join(workspaceRoot, "packages", "presentation", "src", "api.ts"),
        fileName: "runtime.d.ts",
      }),
      applyToEnvironment: (environment) => environment.name === "runtime",
    },
  ],
  builder: {
    async buildApp(builder) {
      for (const name of entries) {
        await builder.build(builder.environments[name]);
      }
    },
  },
  environments: Object.fromEntries(
    entries.map((name) => [
      name,
      {
        consumer: "client",
        build: {
          emptyOutDir: name === "runtime",
          copyPublicDir: name === "runtime",
          manifest: `${name}-manifest.json`,
          rolldownOptions: { input: { [name]: join(packageRoot, "src", `${name}.ts`) } },
        },
      },
    ]),
  ),
  build: {
    outDir: join(
      workspaceRoot,
      "packages",
      "marimo-studio",
      "src",
      "marimo_studio",
      "_static",
      "browser",
    ),
    cssCodeSplit: true,
    // The first browsers with `light-dark()`. For older ones the build replaces it
    // with variables it sets beside `color-scheme`, which a page declares itself.
    cssTarget: ["chrome123", "edge123", "firefox120", "safari17.5"],
    rolldownOptions: {
      // Page code imports the runtime entry's exports as `marimo-studio`.
      preserveEntrySignatures: "exports-only",
      output: {
        entryFileNames: "[name].js",
        chunkFileNames: "chunks/[name]-[hash].js",
        assetFileNames(assetInfo) {
          if (assetInfo.names.some((name) => name.endsWith(".css"))) {
            return "[name][extname]";
          }
          return "assets/[name]-[hash][extname]";
        },
      },
    },
  },
});
