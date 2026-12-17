import { layer } from "@effect/vitest";
import { Effect, FileSystem, Path } from "effect";

import * as Node from "./lib/Node.ts";
import { checksums } from "./package.ts";

const dist = Effect.fnUntraced(function* (files: Readonly<Record<string, string>>) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const directory = yield* fs.makeTempDirectoryScoped({ prefix: "package-test-" });
  for (const [name, content] of Object.entries(files)) {
    yield* fs.writeFileString(path.join(directory, name), content);
  }
  return directory;
});

const wheel = "marimo_studio-0.1.0-py3-none-any.whl";
const sdist = "marimo_studio-0.1.0.tar.gz";

layer(Node.layer)("checksums", (it) => {
  it.effect("lists the wheel and the source distribution in sha256sum format", ({ expect }) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const output = yield* checksums(yield* dist({ [wheel]: "wheel", [sdist]: "sdist" }));
      expect(yield* fs.readFileString(output)).toBe(
        `ba59926159d2aa256eb8739b8da7e2b574b960e1202c6d624cbe981cef996c91  ${wheel}\n` +
          `714772a9f82b2aeb4fa5f7092d00fe4ac4c9cdeb6800840b6ed39ea64c4d785a  ${sdist}\n`,
      );
    }),
  );

  it.effect("rejects a directory without a source distribution", ({ expect }) =>
    Effect.gen(function* () {
      const error = yield* Effect.flip(checksums(yield* dist({ [wheel]: "wheel" })));
      expect(error).toMatchObject({ _tag: "DistributionError", wheels: 1, sdists: 0 });
    }),
  );
});
