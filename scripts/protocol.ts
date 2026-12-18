/**
 * Generate Studio's Python protocol models from `packages/protocol`, or check
 * them and run the protocol conformance tests.
 *
 * `packages/marimo-studio/scripts/generate_protocol.py` drives marimo's
 * `protocols/host/generate.py` from `.cache/marimo`, so it runs with the
 * interpreter of the environment that generator's inline metadata declares.
 *
 * @module
 */
import { Effect, Option } from "effect";
import { Command } from "effect/cli";

import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import { testPython } from "./test-python.ts";

const generator = ".cache/marimo/protocols/host/generate.py";

const generate = Effect.fnUntraced(function* (...flags: ReadonlyArray<string>) {
  const script = ["--no-config", "--script", generator];
  yield* Process.run("uv", ["sync", "--locked", "--quiet", ...script]);
  const python = yield* Process.read("uv", ["python", "find", ...script]);
  yield* Process.run(python, ["packages/marimo-studio/scripts/generate_protocol.py", ...flags]);
});

/** Fail when the committed models are stale, then run the conformance tests. */
export const check = Effect.gen(function* () {
  yield* generate("--check");
  yield* testPython({
    profile: "protocol",
    python: Option.none(),
    parallel: false,
    pytest: ["packages/marimo-studio/tests/protocol", "protocols/studio"],
  });
});

export const command = Command.make("protocol").pipe(
  Command.withDescription("Generate or check Studio's Python protocol models."),
  Command.withSubcommands([
    Command.make("generate", {}, () => generate()).pipe(
      Command.withDescription("Regenerate marimo_studio._protocol from packages/protocol."),
    ),
    Command.make("check", {}, () => check).pipe(
      Command.withDescription("Check the generated models and run the protocol conformance tests."),
    ),
  ]),
);

if (import.meta.main) {
  Node.main(command);
}
