/** Detached Git checkouts of pinned upstream commits, and the manifests of packages built from them. @module */
import { Effect, FileSystem, Path, Schema } from "effect";

import * as Process from "./Process.ts";

export class CheckoutError extends Schema.TaggedError<CheckoutError>()("CheckoutError", {
  detail: Schema.String,
}) {
  override get message(): string {
    return this.detail;
  }
}

export const fail = (detail: string) => Effect.fail(CheckoutError.make({ detail }));

export const Sha = Schema.String.check(Schema.isPattern(/^[0-9a-f]{40}$/));

// vite-plus marks its own subprocesses. The checkouts select another pnpm.
const unmarked = { VP_TOOL_RECURSION: undefined };
export const run = (cwd: string, command: string, args: ReadonlyArray<string>) =>
  Process.run(command, args, { cwd, env: unmarked });
export const read = (cwd: string, command: string, args: ReadonlyArray<string>) =>
  Process.read(command, args, { cwd, env: unmarked });

export const headOf = (directory: string) =>
  read(directory, "git", ["rev-parse", "--verify", "--quiet", "HEAD"]).pipe(
    Effect.orElseSucceed(() => undefined),
  );

const Manifest = Schema.fromJsonString(Schema.Struct({ version: Schema.String }));
export const ManifestFields = Schema.fromJsonString(Schema.Record(Schema.String, Schema.Unknown));

export const readManifest = Effect.fnUntraced(function* (directory: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  return yield* Schema.decodeEffect(Manifest)(
    yield* fs.readFileString(path.join(directory, "package.json")),
  );
});

export const writeManifest = Effect.fnUntraced(function* (
  directory: string,
  manifest: typeof ManifestFields.Type,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  yield* fs.writeFileString(
    path.join(directory, "package.json"),
    `${JSON.stringify(manifest, null, 2)}\n`,
  );
});

/** Leave `directory` as an unmodified, detached checkout of `revision` from `origin`. */
export const checkout = Effect.fnUntraced(function* (
  directory: string,
  origin: string,
  revision: string,
  unavailable: string,
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  yield* fs.makeDirectory(directory, { recursive: true });
  if (!(yield* fs.exists(path.join(directory, ".git")))) {
    yield* run(directory, "git", ["init", "--quiet"]);
    yield* run(directory, "git", ["remote", "add", "origin", origin]);
  }
  if ((yield* read(directory, "git", ["remote", "get-url", "origin"])) !== origin) {
    return yield* fail(`${directory} tracks another repository. Remove it and run setup again.`);
  }
  if ((yield* headOf(directory)) !== revision) {
    yield* run(directory, "git", [
      "fetch",
      "--quiet",
      "--depth=1",
      "--no-tags",
      "origin",
      revision,
    ]).pipe(Effect.mapError(() => CheckoutError.make({ detail: unavailable })));
    yield* run(directory, "git", [
      "-c",
      "advice.detachedHead=false",
      "checkout",
      "--quiet",
      "--force",
      "--detach",
      "FETCH_HEAD",
    ]);
  }
  if (
    (yield* headOf(directory)) !== revision ||
    (yield* read(directory, "git", ["status", "--porcelain", "--untracked-files=no"])) !== ""
  ) {
    return yield* fail(`Expected an unmodified checkout of ${revision} at ${directory}.`);
  }
});
