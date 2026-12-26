/** Build, inspect, and verify the marimo-studio distributions. @module */
import { Console, Duration, Effect, Exit, FileSystem, Path, Schedule, Schema } from "effect";
import { Argument, Command } from "effect/cli";
import { Digest } from "effect/crypto";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

import * as Assets from "./lib/Assets.ts";
import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import { root } from "./lib/Repository.ts";

const tests = "packages/marimo-studio/tests/distribution";

export class DistributionError extends Schema.TaggedError<DistributionError>()(
  "DistributionError",
  {
    directory: Schema.String,
    wheels: Schema.Int,
    sdists: Schema.Int,
  },
) {
  override get message(): string {
    return `Expected one wheel and one source distribution in ${this.directory}, found ${this.wheels} and ${this.sdists}.`;
  }
}

/** The names of the release wheel and source distribution in `directory`. */
export const distributions = Effect.fnUntraced(function* (directory: string) {
  const fs = yield* FileSystem.FileSystem;
  const wheels = yield* fs.glob("marimo_studio-*.whl", { root: directory });
  const sdists = yield* fs.glob("marimo_studio-*.tar.gz", { root: directory });
  if (wheels.length !== 1 || sdists.length !== 1) {
    return yield* DistributionError.make({
      directory,
      wheels: wheels.length,
      sdists: sdists.length,
    });
  }
  const [wheel] = wheels;
  const [sdist] = sdists;
  return { wheel, sdist };
});

const digestOf = Effect.fnUntraced(function* (file: string) {
  const fs = yield* FileSystem.FileSystem;
  const digest = yield* Digest.Digest;
  return yield* digest.digestHex(Digest.sha256, yield* fs.readFile(file));
});

/** Write `SHA256SUMS` in `sha256sum` format beside the distributions. */
export const checksums = Effect.fnUntraced(function* (directory: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const { wheel, sdist } = yield* distributions(directory);
  const lines: Array<string> = [];
  for (const name of [wheel, sdist].toSorted()) {
    lines.push(`${yield* digestOf(path.join(directory, name))}  ${name}`);
  }
  const output = path.join(directory, "SHA256SUMS");
  yield* fs.writeFileString(output, `${lines.join("\n")}\n`);
  return output;
});

export class WheelsDiffer extends Schema.TaggedError<WheelsDiffer>()("WheelsDiffer", {
  wheel: Schema.String,
}) {
  override get message(): string {
    return `${this.wheel} differs from the wheel rebuilt from the source distribution.`;
  }
}

/**
 * Build the wheel and source distribution into `directory` with the locked,
 * hashed build backend, require the wheel rebuilt from the source
 * distribution to be byte-identical, run `twine check` and the archive tests,
 * and write `SHA256SUMS`.
 */
export const build = Effect.fnUntraced(function* (directory: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  yield* fs.remove(directory, { recursive: true, force: true });
  const scratch = yield* fs.makeTempDirectoryScoped({ prefix: "marimo-studio-build-" });
  const constraints = path.join(scratch, "build-constraints.txt");
  yield* fs.writeFileString(
    constraints,
    yield* Process.read("uv", [
      "export",
      "--frozen",
      "--package",
      "marimo-studio",
      "--only-group",
      "marimo-studio-build",
      "--no-emit-workspace",
      "--no-annotate",
      "--no-header",
    ]),
  );
  const locked = ["--build-constraints", constraints, "--require-hashes"];
  yield* Process.run("uv", [
    "build",
    "--package",
    "marimo-studio",
    ...locked,
    "--out-dir",
    directory,
  ]);
  const { wheel, sdist } = yield* distributions(directory);
  const rebuilt = path.join(scratch, "from-sdist");
  yield* Process.run("uv", [
    "build",
    "--wheel",
    path.join(directory, sdist),
    ...locked,
    "--out-dir",
    rebuilt,
  ]);
  if (
    (yield* digestOf(path.join(directory, wheel))) !== (yield* digestOf(path.join(rebuilt, wheel)))
  ) {
    return yield* WheelsDiffer.make({ wheel });
  }
  yield* Process.run("uv", [
    "run",
    "--frozen",
    "--group",
    "release",
    "twine",
    "check",
    path.join(directory, wheel),
    path.join(directory, sdist),
    path.join(rebuilt, wheel),
  ]);
  yield* Process.run("uv", [
    "run",
    "--frozen",
    "pytest",
    "-p",
    "no:cacheprovider",
    "--confcutdir",
    tests,
    `${tests}/test_archives.py`,
    "--distributions",
    directory,
  ]);
  return yield* checksums(directory);
}, Effect.scoped);

export class WheelNotFound extends Schema.TaggedError<WheelNotFound>()("WheelNotFound", {
  directory: Schema.String,
  pattern: Schema.String,
  found: Schema.Int,
}) {
  override get message(): string {
    return `Expected one ${this.pattern} in ${this.directory}, found ${this.found}.`;
  }
}

export class NotPublished extends Schema.TaggedError<NotPublished>()("NotPublished", {
  version: Schema.String,
}) {
  override get message(): string {
    return `PyPI did not publish marimo-studio ${this.version} within three minutes.`;
  }
}

const oneWheel = Effect.fnUntraced(function* (directory: string, pattern: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const wheels = yield* fs.glob(pattern, { root: directory });
  if (wheels.length !== 1) {
    return yield* WheelNotFound.make({ directory, pattern, found: wheels.length });
  }
  const [wheel] = wheels;
  return path.resolve(directory, wheel);
});

// Reads the wheel URL that `uv.lock` records for marimo-export.
const LOCKED_EXPORT_WHEEL = `
import tomllib
with open("uv.lock", "rb") as lock:
    (package,) = (p for p in tomllib.load(lock)["package"] if p["name"] == "marimo-export")
(wheel,) = package["wheels"]
print(wheel["url"])
`;

/**
 * Download the marimo-export wheel that `uv.lock` pins into `directory`, so a
 * test environment can install it from a direct URL.
 */
const lockedExportWheel = Effect.fnUntraced(function* (directory: string) {
  const path = yield* Path.Path;
  const url = yield* Process.read("uv", [
    "run",
    "--no-project",
    "python",
    "-c",
    LOCKED_EXPORT_WHEEL,
  ]);
  const wheel = path.join(directory, path.basename(new URL(url).pathname));
  yield* Process.run("curl", [
    "--fail",
    "--location",
    "--silent",
    "--show-error",
    "--output",
    wheel,
    url,
  ]);
  return wheel;
});

const isolated = ["run", "--no-project", "--isolated"];
const pytest = (module: string, ...options: ReadonlyArray<string>) => [
  "--with",
  "pytest",
  "pytest",
  "-p",
  "no:cacheprovider",
  "--confcutdir",
  tests,
  `${tests}/${module}`,
  ...options,
];
const installed = (version: string) => [
  "--with",
  "basedpyright==1.40.2",
  ...pytest("test_installed.py", "--expected-version", version),
];

/** Run one `uv` phase and print its duration, whether it passes or fails. */
const phase = Effect.fnUntraced(function* (label: string, args: ReadonlyArray<string>) {
  yield* Console.log(`\n${label}`);
  const [duration, exit] = yield* Effect.timed(Effect.exit(Process.run("uv", args)));
  const result = Exit.isSuccess(exit) ? "passed" : "failed";
  yield* Console.log(`${label}: ${Math.round(Duration.toSeconds(duration))}s, ${result}`);
  return yield* exit;
});

/**
 * Install the wheel in `directory` into fresh isolated environments and run
 * the distribution tests: the base installation, a separately packaged
 * provider, the `deno` extra, and saved views that bootstrap their providers.
 * Provider bootstrap installs the marimo-export wheel that `uv.lock` pins from
 * a direct URL, which provider environments carry into their overlay.
 */
export const verify = Effect.fnUntraced(function* (directory: string) {
  const path = yield* Path.Path;
  const fs = yield* FileSystem.FileSystem;
  const wheel = yield* oneWheel(directory, "marimo_studio-*.whl");
  const [, version] = path.basename(wheel).split("-");
  const wheelhouse = yield* fs.makeTempDirectoryScoped({ prefix: "marimo-studio-verify-" });
  const provider = "apps/e2e/fixtures-provider/provider";
  yield* Process.run("uv", ["build", "--wheel", "--out-dir", wheelhouse, provider]);
  const providerWheel = yield* oneWheel(wheelhouse, "marimo_studio_e2e_provider-*.whl");
  const exportWheel = yield* lockedExportWheel(wheelhouse);
  const wheelSource = ["--no-sources-package", "marimo-studio"];

  yield* phase("Base installation", [...isolated, "--with", wheel, ...installed(version)]);
  yield* phase("External provider", [
    ...isolated,
    ...wheelSource,
    "--with",
    wheel,
    "--with",
    provider,
    "--with",
    "ty==0.0.69",
    ...pytest("test_external_provider.py"),
  ]);
  yield* phase("Deno installation", [
    ...isolated,
    "--with",
    `marimo-studio[deno] @ ${pathToFileURL(wheel).href}`,
    ...pytest("test_deno.py"),
  ]);
  yield* phase("Provider bootstrap", [
    ...isolated,
    ...wheelSource,
    "--with",
    wheel,
    "--with",
    exportWheel,
    ...pytest(
      "test_provider_bootstrap.py",
      "--studio-wheel",
      wheel,
      "--provider-wheel",
      providerWheel,
      "--export-wheel",
      exportWheel,
    ),
  ]);
}, Effect.scoped);

/**
 * Wait up to three minutes for PyPI to serve marimo-studio `version`, then
 * run the base and `deno` installation tests against it with cold downloads.
 */
export const verifyPublished = Effect.fnUntraced(function* (version: string) {
  const index = [...isolated, "--no-cache", "--default-index", "https://pypi.org/simple"];
  yield* Process.run("uv", [
    ...index,
    "--with",
    `marimo-studio==${version}`,
    "python",
    "-c",
    `from importlib.metadata import version; assert version("marimo-studio") == "${version}"`,
  ]).pipe(
    Effect.tapError(() => Console.log(`PyPI does not serve marimo-studio ${version} yet.`)),
    Effect.retry({ schedule: Schedule.spaced("10 seconds"), times: 17 }),
    Effect.mapError(() => NotPublished.make({ version })),
  );
  yield* phase("Base installation", [
    ...index,
    "--with",
    `marimo-studio==${version}`,
    ...installed(version),
  ]);
  yield* phase("Deno installation", [
    ...index,
    "--with",
    `marimo-studio[deno]==${version}`,
    ...pytest("test_deno.py"),
  ]);
});

const stageCoinLab = Effect.fnUntraced(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const example = path.join(root, "examples/multi-notebook");
  const destination = path.join(root, "packages/marimo-studio/src/marimo_studio/_static/coin-lab");
  yield* fs.remove(destination, { recursive: true, force: true });
  // Local runs also write caches and build products inside the example.
  for (const file of [
    "studio.toml",
    "theory.py",
    "lab.py",
    "coin_math.py",
    "views/compare/view.toml",
    "views/compare/states.lab.yaml",
    "views/compare/index.html",
    "views/compare/style.css",
    "views/lesson/view.toml",
    "views/lesson/states.lab.yaml",
    "views/lesson/index.html",
    "views/lesson/style.css",
  ]) {
    const target = path.join(destination, file.endsWith(".py") ? `${file}.in` : file);
    yield* fs.makeDirectory(path.dirname(target), { recursive: true });
    yield* fs.copyFile(path.join(example, file), target);
  }
});

const defaultDist = join(root, "dist");

const dist = Argument.Directory("dist", { mustExist: true }).pipe(
  Argument.withDescription("Directory that holds the built distributions."),
  Argument.withDefault(defaultDist),
);

const browser = Argument.Directory("browser", { mustExist: true }).pipe(
  Argument.withDescription("Directory that holds the built browser assets."),
  Argument.withDefault(join(root, "packages/marimo-studio/src/marimo_studio/_static/browser")),
);

export const command = Command.make("package").pipe(
  Command.withDescription("Build, inspect, and verify the marimo-studio distributions."),
  Command.withSubcommands([
    Command.make("demo", {}, () => stageCoinLab()).pipe(
      Command.withDescription("Copy the Coin Lab example into the Python package."),
    ),
    Command.make("assets", { browser }, ({ browser }) =>
      Assets.check(browser, Assets.budgets),
    ).pipe(
      Command.withDescription("Check the browser build's first-load graphs against their budgets."),
    ),
    Command.make(
      "build",
      {
        dist: Argument.Directory("dist").pipe(
          Argument.withDescription("Directory to build the distributions into, replaced first."),
          Argument.withDefault(defaultDist),
        ),
      },
      ({ dist }) => build(dist).pipe(Effect.flatMap(Console.log)),
    ).pipe(
      Command.withDescription(
        "Build and check the wheel and source distribution from the current browser build.",
      ),
    ),
    Command.make("verify", { dist }, ({ dist }) => verify(dist)).pipe(
      Command.withDescription(
        "Install the wheel into fresh isolated environments and run the distribution tests.",
      ),
    ),
    Command.make(
      "verify-published",
      {
        version: Argument.String("version").pipe(
          Argument.withDescription("The released X.Y.Z version."),
          Argument.withSchema(Schema.String.check(Schema.isPattern(/^\d+\.\d+\.\d+$/))),
        ),
      },
      ({ version }) => verifyPublished(version),
    ).pipe(
      Command.withDescription(
        "Wait for PyPI to serve a release, then run the base and Deno installation tests.",
      ),
    ),
    Command.make("checksums", { dist }, ({ dist }) =>
      checksums(dist).pipe(Effect.flatMap(Console.log)),
    ).pipe(Command.withDescription("Write SHA256SUMS for the wheel and the source distribution.")),
  ]),
);

if (import.meta.main) {
  Node.main(command);
}
