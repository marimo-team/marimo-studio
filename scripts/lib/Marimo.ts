/**
 * `.cache/marimo` holds the marimo commit that `marimo.revision` in
 * package.json names, the commit of the release `marimo.version` names. Its
 * `@marimo-team/host-protocol` package is built into `vendor/`, and its
 * frontend is installed with the dependencies and workspace packages it
 * imports, which `packages/outputs` builds marimo's output renderer from.
 *
 * @module
 */
import { Console, Effect, FileSystem, Path, Schema } from "effect";

import * as Checkout from "./Checkout.ts";
import { root } from "./Repository.ts";

const Pins = Schema.fromJsonString(
  Schema.Struct({ marimo: Schema.Struct({ version: Schema.String, revision: Checkout.Sha }) }),
);
const RootManifest = Schema.fromJsonString(
  Schema.Struct({ packageManager: Schema.optionalKey(Schema.String) }),
);

const repository = "https://github.com/marimo-team/marimo.git";
// Built in the checkout and copied into `vendor/`.
const packages = ["host-protocol"] as const;
// Built in the checkout because marimo's frontend imports their `dist/`.
const frontendPackages = ["client"] as const;

export const prepare = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const { revision, version } = (yield* Schema.decodeEffect(Pins)(
    yield* fs.readFileString(path.join(root, "package.json")),
  )).marimo;
  const directory = path.join(root, ".cache", "marimo");
  const inCheckout = (...parts: ReadonlyArray<string>) => path.join(directory, ...parts);

  // Studio runs the released marimo wheel that `marimo.version` names, so the
  // checkout must be that release's commit.
  const checkVersion = Effect.gen(function* () {
    const pyproject = yield* fs.readFileString(inCheckout("pyproject.toml"));
    const released = /^version = "([^"]+)"$/m.exec(pyproject)?.[1];
    if (released !== version) {
      return yield* Checkout.fail(
        `marimo ${revision} is version ${released}, but marimo.version is ${version}.`,
      );
    }
  });
  const stamped = Effect.fnUntraced(function* (name: string) {
    const vendored = path.join(root, "vendor", name);
    return (
      (yield* fs.exists(path.join(vendored, "package.json"))) &&
      (yield* Checkout.readManifest(vendored)).version.endsWith(`.${revision}`)
    );
  });
  // The frontend also imports the model list that `@marimo-team/llm-info`
  // generates. `vendor/` is written last, so its stamp marks a finished run.
  const prepared = Effect.gen(function* () {
    for (const ready of [
      fs.exists(inCheckout(".git")),
      Checkout.headOf(directory).pipe(Effect.map((head) => head === revision)),
      ...packages.map(stamped),
      fs.exists(inCheckout("frontend", "node_modules")),
      fs.exists(inCheckout("packages", "llm-info", "data", "generated")),
      ...frontendPackages.map((name) => fs.exists(inCheckout("packages", name, "dist"))),
    ]) {
      if (!(yield* ready)) {
        return false;
      }
    }
    return true;
  });

  if (yield* prepared) {
    yield* checkVersion;
    yield* Console.log(`marimo ${version} at ${revision} is prepared.`);
    return;
  }

  yield* Checkout.checkout(
    directory,
    repository,
    revision,
    `${repository} does not serve ${revision}.`,
  );
  yield* checkVersion;

  // The checkout builds with its own package manager and lockfile.
  const { packageManager: upstream } = yield* Schema.decodeEffect(RootManifest)(
    yield* fs.readFileString(inCheckout("package.json")),
  );
  const pnpm = yield* Checkout.read(directory, "pnpm", ["--version"]);
  if (upstream !== `pnpm@${pnpm}`) {
    return yield* Checkout.fail(
      `Building marimo ${revision} needs ${upstream}, found pnpm@${pnpm}.`,
    );
  }
  const built = [...packages, ...frontendPackages];
  const filters = built.flatMap((name) => ["--filter", `@marimo-team/${name}`]);
  yield* Checkout.run(directory, "pnpm", [
    "install",
    "--frozen-lockfile",
    "--ignore-scripts",
    ...filters,
    "--filter",
    "@marimo-team/frontend...",
  ]);
  // tsc leaves the output of modules a previous revision had in `dist/`.
  for (const name of built) {
    yield* fs.remove(inCheckout("packages", name, "dist"), { recursive: true, force: true });
  }
  yield* Checkout.run(directory, "pnpm", [...filters, "run", "build"]);
  yield* Checkout.run(directory, "pnpm", ["--filter", "@marimo-team/llm-info", "run", "codegen"]);

  for (const name of packages) {
    const source = inCheckout("packages", name);
    const destination = path.join(root, "vendor", name);
    const {
      scripts: _scripts,
      devDependencies: _devDependencies,
      ...fields
    } = yield* Schema.decodeEffect(Checkout.ManifestFields)(
      yield* fs.readFileString(path.join(source, "package.json")),
    );
    const { version: packageVersion } = yield* Checkout.readManifest(source);
    yield* fs.remove(destination, { recursive: true, force: true });
    yield* fs.makeDirectory(destination, { recursive: true });
    yield* fs.copy(path.join(source, "dist"), path.join(destination, "dist"));
    yield* fs.copyFile(path.join(source, "README.md"), path.join(destination, "README.md"));
    yield* fs.copyFile(inCheckout("LICENSE"), path.join(destination, "LICENSE"));
    // The version names the revision, so the lockfile records which build it installed.
    yield* Checkout.writeManifest(destination, {
      ...fields,
      version: `${packageVersion}-studio.${revision}`,
    });
  }
  yield* Console.log(`Prepared marimo ${version} at ${revision}.`);
});
