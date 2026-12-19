import { layer } from "@effect/vitest";
import { Effect, FileSystem, Path, Schema } from "effect";

import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import { root } from "./lib/Repository.ts";

const RootManifest = Schema.fromJsonString(Schema.Struct({ packageManager: Schema.String }));

// A workspace with this repository's pnpm settings whose packages install a
// vendored package that setup has not built yet, as in a fresh clone.
const freshClone = Effect.gen(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = yield* fs.makeTempDirectoryScoped({ prefix: "setup-test-" });
  const { packageManager } = yield* Schema.decodeEffect(RootManifest)(
    yield* fs.readFileString(path.join(root, "package.json")),
  );
  yield* fs.copyFile(
    path.join(root, "pnpm-workspace.yaml"),
    path.join(directory, "pnpm-workspace.yaml"),
  );
  yield* fs.writeFileString(
    path.join(directory, "package.json"),
    JSON.stringify({
      name: "fresh-clone",
      private: true,
      packageManager,
      scripts: { bootstrap: "node -e \"console.log('bootstrapped')\"" },
      dependencies: { "@marimo-team/host-protocol": "file:./vendor/host-protocol" },
    }),
  );
  return directory;
});

layer(Node.layer)("pnpm bootstrap", (it) => {
  it.effect(
    "runs before the vendored packages exist",
    ({ expect }) =>
      Effect.gen(function* () {
        const directory = yield* freshClone;
        // pnpm turns its check off for the scripts it runs, this test among them.
        const output = yield* Process.read("pnpm", ["bootstrap"], {
          cwd: directory,
          env: { pnpm_config_verify_deps_before_run: undefined },
        });
        expect(output).toContain("bootstrapped");
      }),
    60_000,
  );
});
