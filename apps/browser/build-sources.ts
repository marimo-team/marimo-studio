import type { Dirent } from "node:fs";
import type { Plugin } from "vite";

import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { readdir, readFile, stat, writeFile } from "node:fs/promises";
import { dirname, isAbsolute, join, relative, sep } from "node:path";

export interface BuildSources {
  readonly schema: 1;
  readonly output: string;
  readonly files: Readonly<Record<string, string>>;
}

const toPosix = (path: string) => path.split(sep).join("/");

// Paths below dot directories hold generated or cached files, and paths below
// `node_modules` are identified by `pnpm-lock.yaml`.
const workspacePath = (root: string, file: string): string | undefined => {
  const path = relative(root, file);
  if (
    path === "" ||
    isAbsolute(path) ||
    path.split(sep).some((segment) => segment.startsWith(".") || segment === "node_modules")
  ) {
    return undefined;
  }
  return path;
};

const ownerPackage = (root: string, file: string): string | undefined => {
  let directory = dirname(file);
  while (workspacePath(root, directory) !== undefined) {
    if (existsSync(join(directory, "package.json"))) {
      return directory;
    }
    directory = dirname(directory);
  }
  return undefined;
};

const treeFiles = async (directory: string): Promise<Array<string>> => {
  let entries: Array<Dirent>;
  try {
    entries = await readdir(directory, { withFileTypes: true });
  } catch (cause: unknown) {
    if (cause instanceof Error && "code" in cause && cause.code === "ENOENT") {
      return [];
    }
    throw cause;
  }
  const nested = await Promise.all(
    entries
      .filter((entry) => !entry.name.startsWith(".") && entry.name !== "node_modules")
      .map(async (entry) => {
        const path = join(directory, entry.name);
        if (entry.isDirectory()) {
          return treeFiles(path);
        }
        return entry.isFile() ? [path] : [];
      }),
  );
  return nested.flat();
};

/**
 * Return the files that shape a build as sorted paths relative to `root`: the
 * workspace files among `moduleIds`, the `package.json` and `src` tree of each
 * package that owns one, the workspace `configFiles`, and `pnpm-lock.yaml`. A package's
 * `src` tree also covers files the module graph does not list, such as CSS
 * `@import` partials and modules that only a worker build reads.
 */
export const workspaceSources = async (
  root: string,
  moduleIds: Iterable<string>,
  configFiles: Iterable<string>,
): Promise<Array<string>> => {
  const modules: Array<string> = [];
  const packages = new Set<string>();
  for (const id of moduleIds) {
    const [file = ""] = id.split("?", 1);
    if (id.startsWith("\0") || !isAbsolute(file) || workspacePath(root, file) === undefined) {
      continue;
    }
    modules.push(file);
    const owner = ownerPackage(root, file);
    if (owner !== undefined) {
      packages.add(owner);
    }
  }
  const files = [
    join(root, "pnpm-lock.yaml"),
    ...modules,
    ...configFiles,
    ...[...packages].map((directory) => join(directory, "package.json")),
    ...(
      await Promise.all([...packages].map((directory) => treeFiles(join(directory, "src"))))
    ).flat(),
  ];
  const paths = new Set<string>();
  for (const file of files) {
    const path = workspacePath(root, file);
    if (path !== undefined) {
      paths.add(toPosix(path));
    }
  }
  return [...paths].sort();
};

/** Return the SHA-256 of `content` with LF line endings, matching CRLF and LF checkouts. */
export const sourceDigest = (content: Buffer): string =>
  createHash("sha256")
    .update(content.toString("latin1").replaceAll("\r\n", "\n"), "latin1")
    .digest("hex");

/**
 * Record the content of the files that shape the build in `build-sources.json`
 * beside the output directory, so a source checkout can tell when its browser
 * assets no longer match their sources. The record covers the module graphs
 * of every environment the app builds into that directory.
 */
export const buildSources = ({ root }: { root: string }): Plugin => {
  let configFiles: ReadonlyArray<string> = [];
  let started: number | undefined;
  let output: string | undefined;
  const moduleIds = new Set<string>();
  return {
    name: "marimo-studio-build-sources",
    apply: "build",
    // One instance sees every environment's graph, and writes once they are all built.
    sharedDuringBuild: true,
    configResolved(config) {
      configFiles = [
        ...(config.configFile === undefined ? [] : [config.configFile]),
        ...config.configFileDependencies,
      ];
    },
    buildStart() {
      started ??= Date.now();
    },
    generateBundle(outputOptions) {
      if (outputOptions.dir === undefined || (output ?? outputOptions.dir) !== outputOptions.dir) {
        throw new Error("Browser build sources require one directory build output.");
      }
      output = outputOptions.dir;
      for (const id of this.getModuleIds()) {
        moduleIds.add(id);
      }
    },
    buildApp: {
      order: "post",
      async handler() {
        if (output === undefined || started === undefined) {
          throw new Error("Browser build sources require a directory build output.");
        }
        const since = started;
        const paths = await workspaceSources(root, moduleIds, configFiles);
        const digests = await Promise.all(
          paths.map(async (path) => {
            const file = join(root, path);
            const [content, stats] = await Promise.all([readFile(file), stat(file)]);
            // A digest read after a later edit would describe code the bundle lacks.
            if (stats.mtimeMs > since) {
              throw new Error(
                `${path} changed while the browser assets were building. Run \`pnpm build\` again.`,
              );
            }
            return [path, sourceDigest(content)] as const;
          }),
        );
        const sources: BuildSources = {
          schema: 1,
          output: toPosix(relative(root, output)),
          files: Object.fromEntries(digests),
        };
        // The record sits beside the served asset directory.
        await writeFile(
          join(output, "..", "build-sources.json"),
          `${JSON.stringify(sources, null, 2)}\n`,
          "utf8",
        );
      },
    },
  };
};
