/** Run one Python test profile through uv, and through pixi when it needs Quarto and Tectonic. @module */
import { Effect, Option } from "effect";
import { Argument, Command, Flag } from "effect/cli";

import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import { prefetch } from "./tex-packages.ts";

const names = [
  "all",
  "standard",
  "supported-python",
  "native",
  "deno",
  "pixi",
  "protocol",
  "live",
] as const;

export type Profile = (typeof names)[number];

interface Selection {
  /** The pytest marker expression, or every test. */
  readonly marker?: string;
  /** The uv dependency group pytest runs with. */
  readonly group: "test" | "test-deno";
  /** Whether pytest runs under `pixi run`, which provides Quarto and Tectonic. */
  readonly pixi: boolean;
}

/** Each profile selects tests by pytest marker. */
const profiles: Readonly<Record<Profile, Selection>> = {
  all: { group: "test", pixi: true },
  standard: {
    marker:
      "not native_process and not deno and not pixi and not marimo_checkout and not marimo_host",
    group: "test",
    pixi: false,
  },
  "supported-python": { marker: "supported_python", group: "test", pixi: false },
  native: { marker: "native_process", group: "test", pixi: false },
  deno: { marker: "deno", group: "test-deno", pixi: false },
  pixi: { marker: "pixi", group: "test", pixi: true },
  protocol: { marker: "marimo_checkout", group: "test", pixi: false },
  live: { marker: "marimo_host", group: "test", pixi: false },
};

/** The command line that runs pytest for `profile`. */
export const pytestCommand = (options: {
  readonly profile: Profile;
  readonly python: Option.Option<string>;
  readonly parallel: boolean;
  readonly pytest: ReadonlyArray<string>;
}): ReadonlyArray<string> => {
  const { marker, group, pixi } = profiles[options.profile];
  const uv = Option.match(options.python, {
    // An explicit Python gets a frozen environment with only the test group.
    onSome: (python) => [
      "--frozen",
      "--isolated",
      "--no-dev",
      "--group",
      group,
      "--python",
      python,
    ],
    onNone: () => (group === "test" ? [] : ["--group", group]),
  });
  // Process tests and the complete run share loadgroup-scheduled fixtures.
  const distribution =
    options.profile === "all" || options.profile === "native" ? "loadgroup" : "worksteal";
  return [
    ...(pixi ? ["pixi", "run", "--locked"] : []),
    "uv",
    "run",
    ...uv,
    "pytest",
    ...(options.parallel ? ["-n", "auto", "--maxprocesses=8", "--dist", distribution] : []),
    ...(marker === undefined ? [] : ["-m", marker]),
    ...options.pytest,
  ];
};

const deno =
  "from marimo_studio._providers.builtin import _deno; assert _deno.deno_availability().available";
const pixiTools =
  "from marimo_studio._providers.builtin import latex, quarto; " +
  "tools = [module.provider.availability() for module in (latex, quarto)]; " +
  "assert all(item.available for item in tools), tools";

/** Run pytest for one profile, after checking the tools it needs. */
export const testPython = Effect.fnUntraced(function* (
  options: Parameters<typeof pytestCommand>[0],
) {
  const [command, ...args] = pytestCommand(options);
  const pytest = args.indexOf("pytest");
  const python = (code: string) =>
    Process.run(command, [...args.slice(0, pytest), "python", "-c", code]);
  // Check the provider tools first, so a missing tool fails with its own
  // reason instead of a skipped or failing test.
  if (options.profile === "deno") {
    yield* python(deno);
  }
  if (options.profile === "pixi") {
    yield* python(pixiTools);
  }
  if (profiles[options.profile].pixi) {
    yield* prefetch;
  }
  yield* Process.run(command, args);
});

export const command = Command.make(
  "test-python",
  {
    profile: Flag.Literals("profile", names).pipe(
      Flag.withDescription("The tests to select. `all` runs every test through pixi."),
      Flag.withDefault<Profile>("all"),
    ),
    python: Flag.String("python").pipe(
      Flag.withDescription("Run in a frozen, isolated environment for this Python version."),
      Flag.optional,
    ),
    parallel: Flag.Boolean("parallel").pipe(
      Flag.withDescription("Distribute tests across up to eight workers."),
      Flag.withDefault(false),
    ),
    pytest: Argument.String("pytest").pipe(
      Argument.withDescription("Paths and flags forwarded to pytest, after `--`."),
      Argument.variadic(),
    ),
  },
  testPython,
).pipe(Command.withDescription("Run a Python test profile."));

if (import.meta.main) {
  Node.main(command);
}
