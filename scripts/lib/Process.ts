/** Run repository commands and fail on a non-zero exit. @module */
import { Effect, Schema, Stream } from "effect";
import { ChildProcess, ChildProcessSpawner } from "effect/process";

import { root } from "./Repository.ts";

export class CommandFailed extends Schema.TaggedError<CommandFailed>()("CommandFailed", {
  command: Schema.String,
  exitCode: Schema.Int,
  stderr: Schema.String,
}) {
  override get message(): string {
    return `${this.command} exited with ${this.exitCode}.\n${this.stderr}`;
  }
}

const line = (command: string, args: ReadonlyArray<string>) => [command, ...args].join(" ");

export interface Options {
  /** The working directory, the repository root by default. */
  readonly cwd?: string | undefined;
  /** Variables to set over the inherited environment. `undefined` removes one. */
  readonly env?: Readonly<Record<string, string | undefined>> | undefined;
}

/** Run `command` and return its trimmed standard output. */
export const read = Effect.fnUntraced(function* (
  command: string,
  args: ReadonlyArray<string>,
  { cwd = root, env }: Options = {},
) {
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const handle = yield* spawner.spawn(
    ChildProcess.make(command, args, { cwd, env: { ...env }, extendEnv: true }),
  );
  const [stdout, stderr, exitCode] = yield* Effect.all(
    [
      Stream.mkString(Stream.decodeText(handle.stdout)),
      Stream.mkString(Stream.decodeText(handle.stderr)),
      handle.exitCode,
    ],
    { concurrency: "unbounded" },
  );
  if (exitCode !== 0) {
    return yield* CommandFailed.make({ command: line(command, args), exitCode, stderr });
  }
  return stdout.trim();
}, Effect.scoped);

/** Run `command` with the caller's terminal as its input and output. */
export const run = Effect.fnUntraced(function* (
  command: string,
  args: ReadonlyArray<string>,
  { cwd = root, env }: Options = {},
) {
  const spawner = yield* ChildProcessSpawner.ChildProcessSpawner;
  const exitCode = yield* spawner.exitCode(
    ChildProcess.make(command, args, {
      cwd,
      env: { ...env },
      extendEnv: true,
      stdin: "inherit",
      stdout: "inherit",
      stderr: "inherit",
    }),
  );
  if (exitCode !== 0) {
    return yield* CommandFailed.make({ command: line(command, args), exitCode, stderr: "" });
  }
});
