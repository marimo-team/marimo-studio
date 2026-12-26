/** Measure the browser build's first-load graphs against their byte budgets. @module */
import { Console, Effect, FileSystem, Path, Schema } from "effect";
import { gzipSync } from "node:zlib";

const Chunk = Schema.Struct({
  file: Schema.String,
  isEntry: Schema.optionalKey(Schema.Boolean),
  imports: Schema.optionalKey(Schema.Array(Schema.String)),
  css: Schema.optionalKey(Schema.Array(Schema.String)),
  assets: Schema.optionalKey(Schema.Array(Schema.String)),
});
const Manifest = Schema.fromJsonString(Schema.Record(Schema.String, Chunk));
type Chunks = typeof Manifest.Type;

/** Raw and gzip byte limits for one group of files. */
export interface Budget {
  readonly raw: number;
  readonly gzip: number;
}

export interface Budgets {
  /** First-load graph of each entry in the entry manifests, by entry file. */
  readonly entries: Readonly<Record<string, Budget>>;
  /**
   * The files the shell's source editor loads beyond the shell's first load:
   * its chunk and the CodeMirror chunks it imports, which the language chunks
   * import too. Each language chunk loads on its own when a document needs it.
   */
  readonly sourceEditor: Budget;
  /** First-load graph of marimo's output renderer in `renderer/`. */
  readonly renderer: Budget;
  /** Every file in `renderer/`, including plugins that load on first use. */
  readonly rendererDirectory: Budget;
  /** Every file in `wheels/`: the marimo wheel a `browser` page's worker installs. */
  readonly wheels: Budget;
}

const KiB = 1024;

/**
 * The page runtime measured 466.0 KiB and 156.0 KiB gzip on first load, most
 * of it Effect's schema, HTTP API client, and stream modules and the host
 * protocol's schemas. The snapshot and browser hosts, render elements with pdf.js, and the Arrow
 * decoder load on demand. The shell measured 1272 KiB and
 * 731 KiB gzip with its stylesheet, brand marks, and marimo's fonts, of which
 * a browser loads those the shell shows. The rest is mostly Effect and React DOM. Its source editor measured 415 KiB and 133 KiB gzip, almost all
 * of it CodeMirror and Lezer. The dock in marimo's editor page measured 150 KiB
 * and 44 KiB gzip, most of it Effect's schema modules. marimo's output renderer measured 5.1 MiB and
 * 2.0 MiB gzip on first load, with every font its stylesheet names, and its
 * directory 17.8 MiB and 5.6 MiB gzip, most of it plugins that load on first
 * use, such as Plotly at 4.4 MiB. The marimo wheel measured 2.2 MiB, which
 * gzip does not shrink. The page runtime's budget keeps 10 percent above its
 * measurement, rounded up to 4 KiB, and the others 11 to 15 percent.
 */
export const budgets: Budgets = {
  entries: {
    "runtime.js": { raw: 516 * KiB, gzip: 172 * KiB },
    "studio.js": { raw: 1440 * KiB, gzip: 832 * KiB },
    "dock.js": { raw: 168 * KiB, gzip: 50 * KiB },
  },
  sourceEditor: { raw: 470 * KiB, gzip: 150 * KiB },
  renderer: { raw: 5900 * KiB, gzip: 2400 * KiB },
  rendererDirectory: { raw: 20_480 * KiB, gzip: 6400 * KiB },
  wheels: { raw: 2560 * KiB, gzip: 2560 * KiB },
};

export interface Measurement {
  readonly label: string;
  readonly raw: number;
  readonly gzip: number;
  readonly budget: Budget;
}

export class ManifestError extends Schema.TaggedError<ManifestError>()("ManifestError", {
  manifest: Schema.String,
  detail: Schema.String,
}) {
  override get message(): string {
    return `${this.manifest} ${this.detail}.`;
  }
}

export class BudgetExceeded extends Schema.TaggedError<BudgetExceeded>()("BudgetExceeded", {
  labels: Schema.Array(Schema.String),
}) {
  override get message(): string {
    return `Browser assets exceed their budget: ${this.labels.join(", ")}.`;
  }
}

/** The manifests of the browser build, one per entry, relative to its directory. */
const entryManifests = ["runtime-manifest.json", "studio-manifest.json", "dock-manifest.json"];
/** The shell's lazily loaded source editor, by its key in the shell's manifest. */
const sourceEditor = { entry: "studio.js", key: "../../packages/studio/src/ui/SourceEditor.tsx" };

const readManifest = Effect.fnUntraced(function* (directory: string, name: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const text = yield* fs.readFileString(path.join(directory, name));
  return yield* Schema.decodeEffect(Manifest)(text);
});

const entryKeys = (chunks: Chunks) =>
  new Map(
    Object.entries(chunks)
      .filter(([, chunk]) => chunk.isEntry === true)
      .map(([key, chunk]) => [chunk.file, key]),
  );

/** The files a chunk loads before it runs: the chunk and its static imports with their styles and assets. */
const firstLoad = Effect.fnUntraced(function* (
  directory: string,
  manifest: string,
  chunks: Chunks,
  start: string,
) {
  const path = yield* Path.Path;
  const files = new Set<string>();
  const visited = new Set<string>();
  const pending = [start];
  for (let key = pending.pop(); key !== undefined; key = pending.pop()) {
    if (visited.has(key)) {
      continue;
    }
    visited.add(key);
    const chunk = chunks[key];
    if (chunk === undefined) {
      return yield* ManifestError.make({
        manifest,
        detail: `imports ${key}, which it does not list`,
      });
    }
    for (const file of [chunk.file, ...(chunk.css ?? []), ...(chunk.assets ?? [])]) {
      files.add(path.join(directory, file));
    }
    pending.push(...(chunk.imports ?? []));
  }
  return files;
});

const measure = Effect.fnUntraced(function* (
  label: string,
  files: Iterable<string>,
  budget: Budget,
) {
  const fs = yield* FileSystem.FileSystem;
  let raw = 0;
  let gzip = 0;
  for (const file of files) {
    const bytes = yield* fs.readFile(file);
    raw += bytes.length;
    gzip += gzipSync(bytes, { level: 9 }).length;
  }
  return { label, raw, gzip, budget } satisfies Measurement;
});

/** Every file below `directory`. */
const filesIn = Effect.fnUntraced(function* (directory: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const found: Array<string> = [];
  for (const relative of yield* fs.readDirectory(directory, { recursive: true })) {
    const file = path.join(directory, relative);
    if ((yield* fs.stat(file)).type === "File") {
      found.push(file);
    }
  }
  return found;
});

/** Measure every budgeted graph of the browser build in `root`. */
export const measureAll = Effect.fnUntraced(function* (root: string, budgets: Budgets) {
  const path = yield* Path.Path;
  const measurements: Array<Measurement> = [];

  const builds = [];
  for (const manifest of entryManifests) {
    const chunks = yield* readManifest(root, manifest);
    builds.push({ manifest, chunks, entries: entryKeys(chunks) });
  }
  const actual = builds.flatMap(({ entries }) => [...entries.keys()]).toSorted();
  const expected = Object.keys(budgets.entries).toSorted();
  if (actual.join(", ") !== expected.join(", ")) {
    return yield* ManifestError.make({
      manifest: entryManifests.join(" and "),
      detail: `have the entries ${actual.join(", ")}, and the budgets cover ${expected.join(", ")}`,
    });
  }
  for (const { manifest, chunks, entries } of builds) {
    for (const [file, key] of entries) {
      const files = yield* firstLoad(root, manifest, chunks, key);
      measurements.push(yield* measure(`${file} first load`, files, budgets.entries[file]));
      if (file !== sourceEditor.entry) {
        continue;
      }
      if (chunks[sourceEditor.key] === undefined) {
        return yield* ManifestError.make({ manifest, detail: `does not list ${sourceEditor.key}` });
      }
      const editor = yield* firstLoad(root, manifest, chunks, sourceEditor.key);
      const lazy = [...editor].filter((editorFile) => !files.has(editorFile));
      measurements.push(yield* measure("source editor", lazy, budgets.sourceEditor));
    }
  }

  const renderer = path.join(root, "renderer");
  const rendererChunks = yield* readManifest(renderer, "manifest.json");
  const rendererEntry = entryKeys(rendererChunks).get("renderer.js");
  if (rendererEntry === undefined) {
    return yield* ManifestError.make({
      manifest: "renderer/manifest.json",
      detail: "has no renderer.js entry",
    });
  }
  const rendererFiles = yield* firstLoad(
    renderer,
    "renderer/manifest.json",
    rendererChunks,
    rendererEntry,
  );
  // The renderer's stylesheet is emitted outside its entry chunk.
  rendererFiles.add(path.join(renderer, "renderer.css"));
  measurements.push(
    yield* measure("renderer first load", rendererFiles, budgets.renderer),
    yield* measure("renderer directory", yield* filesIn(renderer), budgets.rendererDirectory),
    yield* measure("marimo wheel", yield* filesIn(path.join(root, "wheels")), budgets.wheels),
  );
  return measurements;
});

const kib = (bytes: number) => `${(bytes / KiB).toFixed(1)} KiB`;

/** Print every measurement, then fail when one exceeds its budget. */
export const check = Effect.fnUntraced(function* (root: string, budgets: Budgets) {
  const measurements = yield* measureAll(root, budgets);
  for (const { label, raw, gzip, budget } of measurements) {
    yield* Console.log(
      `${label}: ${kib(raw)} of ${kib(budget.raw)}, ${kib(gzip)} of ${kib(budget.gzip)} gzip`,
    );
  }
  const exceeded = measurements
    .filter(({ raw, gzip, budget }) => raw > budget.raw || gzip > budget.gzip)
    .map(({ label }) => label);
  if (exceeded.length > 0) {
    return yield* BudgetExceeded.make({ labels: exceeded });
  }
});
