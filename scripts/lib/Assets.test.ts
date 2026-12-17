import { layer } from "@effect/vitest";
import { Effect, FileSystem, Path } from "effect";

import * as Assets from "./Assets.ts";
import * as Node from "./Node.ts";
import { root } from "./Repository.ts";

const runtimeManifest = {
  "src/runtime.ts": {
    file: "runtime.js",
    isEntry: true,
    imports: ["shared"],
    dynamicImports: ["lazy"],
  },
  shared: { file: "chunks/shared.js", imports: ["leaf"] },
  leaf: { file: "chunks/leaf.js" },
  lazy: { file: "chunks/lazy.js", isDynamicEntry: true },
};
const sourceEditor = "../../packages/studio/src/ui/SourceEditor.tsx";
const studioManifest = {
  "src/studio.ts": {
    file: "studio.js",
    isEntry: true,
    imports: ["react"],
    dynamicImports: [sourceEditor],
    css: ["studio.css"],
    assets: ["assets/brand.svg"],
  },
  react: { file: "chunks/react.js" },
  [sourceEditor]: {
    file: "chunks/SourceEditor.js",
    isDynamicEntry: true,
    imports: ["src/studio.ts", "codemirror"],
    dynamicImports: ["python"],
  },
  codemirror: { file: "chunks/codemirror.js" },
  python: { file: "chunks/python.js", isDynamicEntry: true, imports: [sourceEditor, "codemirror"] },
};
const dockManifest = {
  "src/dock.ts": { file: "dock.js", isEntry: true },
};
const rendererManifest = {
  "bundle/renderer.tsx": {
    file: "renderer.js",
    isEntry: true,
    imports: ["react"],
    dynamicImports: ["plot"],
    assets: ["assets/font.woff2"],
  },
  react: { file: "chunks/react.js" },
  plot: { file: "chunks/plot.js" },
};
// Each file's size is a distinct power of ten, so a sum names the files it counts.
const files = {
  "runtime.js": 1,
  "chunks/shared.js": 10,
  "chunks/leaf.js": 100,
  "chunks/lazy.js": 1000,
  "studio.js": 2,
  "dock.js": 7,
  "studio.css": 20,
  "assets/brand.svg": 200,
  "chunks/react.js": 2000,
  "chunks/SourceEditor.js": 4,
  "chunks/codemirror.js": 40,
  "chunks/python.js": 400,
  "renderer/renderer.js": 3,
  "renderer/renderer.css": 30,
  "renderer/chunks/react.js": 300,
  "renderer/assets/font.woff2": 3000,
  "renderer/chunks/plot.js": 30_000,
  "wheels/marimo-0.0.0-py3-none-any.whl": 5,
  "wheels/marimo.json": 50,
};

const ample = { raw: 1_000_000, gzip: 1_000_000 };
const budgets: Assets.Budgets = {
  entries: { "runtime.js": ample, "studio.js": ample, "dock.js": ample },
  sourceEditor: ample,
  renderer: ample,
  rendererDirectory: ample,
  wheels: ample,
};

/** Write the fake browser build into a temporary directory and return it. */
const build = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const root = yield* fs.makeTempDirectoryScoped({ prefix: "assets-test-" });
  const write = Effect.fnUntraced(function* (relative: string, content: string) {
    const file = path.join(root, relative);
    yield* fs.makeDirectory(path.dirname(file), { recursive: true });
    yield* fs.writeFileString(file, content);
  });
  yield* write("runtime-manifest.json", JSON.stringify(runtimeManifest));
  yield* write("studio-manifest.json", JSON.stringify(studioManifest));
  yield* write("dock-manifest.json", JSON.stringify(dockManifest));
  yield* write("renderer/manifest.json", JSON.stringify(rendererManifest));
  for (const [relative, size] of Object.entries(files)) {
    yield* write(relative, "x".repeat(size));
  }
  return root;
});

const measurements = Effect.flatMap(build, (root) => Assets.measureAll(root, budgets));

layer(Node.layer)("asset budgets", (it) => {
  it.effect(
    "a first load counts static imports with their styles and assets, without dynamic imports",
    ({ expect }) =>
      Effect.gen(function* () {
        const raw = Object.fromEntries((yield* measurements).map(({ label, raw }) => [label, raw]));
        expect(raw).toMatchObject({
          "runtime.js first load": 111,
          "studio.js first load": 2222,
          "dock.js first load": 7,
          "renderer first load": 3333,
        });
      }),
  );

  it.effect(
    "the source editor counts the chunks it loads beyond the shell's first load, without language chunks",
    ({ expect }) =>
      Effect.gen(function* () {
        const editor = (yield* measurements).find(({ label }) => label === "source editor");
        expect(editor?.raw).toBe(44);
      }),
  );

  it.effect("the renderer directory counts every file it holds", ({ expect }) =>
    Effect.gen(function* () {
      const directory = (yield* measurements).find(({ label }) => label === "renderer directory");
      expect(directory?.raw).toBe(33_333 + JSON.stringify(rendererManifest).length);
    }),
  );

  it.effect("the marimo wheel counts every file in its directory", ({ expect }) =>
    Effect.gen(function* () {
      const wheel = (yield* measurements).find(({ label }) => label === "marimo wheel");
      expect(wheel?.raw).toBe(55);
    }),
  );

  it.effect("an entry without a budget fails the check", ({ expect }) =>
    Effect.gen(function* () {
      const error = yield* Effect.flip(
        Assets.check(yield* build, {
          ...budgets,
          entries: { "runtime.js": ample, "studio.js": ample },
        }),
      );
      expect(error).toMatchObject({ _tag: "ManifestError" });
    }),
  );

  it.effect("a graph over its budget fails with its label", ({ expect }) =>
    Effect.gen(function* () {
      const error = yield* Effect.flip(
        Assets.check(yield* build, { ...budgets, renderer: { raw: 3332, gzip: 1_000_000 } }),
      );
      expect(error).toMatchObject({ _tag: "BudgetExceeded", labels: ["renderer first load"] });
    }),
  );

  it.effect(
    "the frontend guide's budget table lists the budgets the check enforces",
    ({ expect }) =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const guide = yield* fs.readFileString(path.join(root, "development_docs", "frontend.md"));
        const section = guide.slice(guide.indexOf("## Asset budgets"));
        const documented = [
          ...section.matchAll(/^\|.*\|\s*([\d,]+) KiB \|\s*([\d,]+) KiB \|$/gm),
        ].map(
          ([, raw = "", gzip = ""]) => `${raw.replaceAll(",", "")}/${gzip.replaceAll(",", "")}`,
        );
        const { entries, sourceEditor, renderer, rendererDirectory, wheels } = Assets.budgets;
        const enforced = [
          ...Object.values(entries),
          sourceEditor,
          renderer,
          rendererDirectory,
          wheels,
        ].map(({ raw, gzip }) => `${raw / 1024}/${gzip / 1024}`);
        expect(documented.toSorted()).toEqual(enforced.toSorted());
      }),
  );
});
