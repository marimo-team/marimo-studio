import { layer } from "@effect/vitest";
import { Effect, FileSystem, Path, Sink, Stream } from "effect";
import { ChildProcess, ChildProcessSpawner } from "effect/process";
import { devNull } from "node:os";

import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import { checkTag, previewVersion, publishPreview, requireChecks } from "./release.ts";

interface Reply {
  readonly exitCode?: number;
  readonly stdout?: string;
  readonly stderr?: string;
}

/** A spawner that answers each command from `reply` and records its argv. */
const fakeSpawner = (reply: (argv: ReadonlyArray<string>) => Reply) => {
  const calls: Array<ReadonlyArray<string>> = [];
  const bytes = (text: string) =>
    text === "" ? Stream.empty : Stream.make(new TextEncoder().encode(text));
  const spawner = ChildProcessSpawner.make((command) => {
    const argv = ChildProcess.isStandardCommand(command)
      ? [command.command, ...command.args.map(String)]
      : [];
    calls.push(argv);
    const { exitCode = 0, stdout = "", stderr = "" } = reply(argv);
    return Effect.succeed(
      ChildProcessSpawner.makeHandle({
        pid: ChildProcessSpawner.ProcessId(1),
        exitCode: Effect.succeed(ChildProcessSpawner.ExitCode(exitCode)),
        exitStatus: Effect.succeed({
          _tag: "Exited",
          code: ChildProcessSpawner.ExitCode(exitCode),
        }),
        isRunning: Effect.succeed(false),
        kill: () => Effect.void,
        unref: Effect.succeed(Effect.void),
        stdin: Sink.drain,
        stdout: bytes(stdout),
        stderr: bytes(stderr),
        all: Stream.empty,
        getInputFd: () => Sink.drain,
        getOutputFd: () => Stream.empty,
      }),
    );
  });
  return {
    calls,
    run: Effect.provideService(ChildProcessSpawner.ChildProcessSpawner, spawner),
  };
};

const commit = "a".repeat(40);
const runList =
  (state: "missing" | "pending" | "failed" | "success") => (argv: ReadonlyArray<string>) => {
    const url = `https://example.test/${argv[argv.indexOf("--workflow") + 1]}`;
    const runs = {
      missing: [],
      pending: [{ databaseId: 123, status: "in_progress", conclusion: "", url }],
      failed: [{ databaseId: 123, status: "completed", conclusion: "failure", url }],
      success: [{ databaseId: 123, status: "completed", conclusion: "success", url }],
    }[state];
    return { stdout: JSON.stringify(runs) };
  };

layer(Node.layer)("require-checks", (it) => {
  it.effect.each(["missing", "pending", "failed"] as const)(
    "a %s CI run blocks the commit",
    (state, { expect }) =>
      Effect.gen(function* () {
        const fake = fakeSpawner(runList(state));
        const error = yield* fake.run(Effect.flip(requireChecks(commit)));
        expect(error).toMatchObject({ _tag: "WorkflowNotPassed", workflow: "CI", commit });
      }),
  );

  it.effect("passing runs on main for the commit satisfy every required workflow", ({ expect }) =>
    Effect.gen(function* () {
      const fake = fakeSpawner(runList("success"));
      yield* fake.run(requireChecks(commit));
      const flag = (argv: ReadonlyArray<string>, name: string) => argv[argv.indexOf(name) + 1];
      expect(fake.calls.map((argv) => flag(argv, "--workflow"))).toEqual([
        "ci.yml",
        "platforms.yml",
        "pages.yml",
      ]);
      for (const argv of fake.calls) {
        expect([flag(argv, "--branch"), flag(argv, "--commit"), flag(argv, "--event")]).toEqual([
          "main",
          commit,
          "push",
        ]);
      }
    }),
  );
});

layer(Node.layer)("check-tag", (it) => {
  interface Tag {
    readonly version?: string;
    readonly type?: string;
    readonly tagCommit?: string;
    readonly onMain?: boolean;
    readonly notes?: string;
  }
  const checkRelease = Effect.fnUntraced(function* (tag: string, options: Tag = {}) {
    const { version = "0.1.0", type = "tag", tagCommit = commit, onMain = true } = options;
    const fake = fakeSpawner((argv) => {
      if (argv[0] === "uv") {
        return { stdout: `${version}\n` };
      }
      if (argv[1] === "cat-file") {
        return { stdout: `${type}\n` };
      }
      if (argv[1] === "rev-list") {
        return { stdout: `${tagCommit}\n` };
      }
      if (argv[1] === "merge-base") {
        return { exitCode: onMain ? 0 : 1 };
      }
      return runList("success")(argv);
    });
    const fs = yield* FileSystem.FileSystem;
    const path = yield* Path.Path;
    const root = yield* fs.makeTempDirectoryScoped({ prefix: "check-tag-" });
    const notes = path.join(root, ".github", "release-notes");
    yield* fs.makeDirectory(notes, { recursive: true });
    yield* fs.writeFileString(path.join(notes, "v0.1.0.md"), options.notes ?? "notes\n");
    const result = yield* fake.run(Effect.result(checkTag(tag, commit, root)));
    return { gh: fake.calls.filter((argv) => argv[0] === "gh"), result };
  });

  it.effect(
    "a matching annotated tag on main passes and requires the workflows of its commit",
    ({ expect }) =>
      Effect.gen(function* () {
        const { gh, result } = yield* checkRelease("v0.1.0");
        expect(result).toMatchObject({ _tag: "Success" });
        expect(gh).toHaveLength(3);
      }),
  );

  it.effect.each([
    ["tag", "v0.1.0-rc1", {}],
    ["version", "v0.1.0", { version: "0.1.1" }],
    ["notes", "v0.1.0", { notes: "" }],
    ["annotation", "v0.1.0", { type: "commit" }],
    ["commit", "v0.1.0", { tagCommit: "b".repeat(40) }],
    ["ancestry", "v0.1.0", { onMain: false }],
  ] as const)("a %s mismatch rejects the release", ([reason, tag, options], { expect }) =>
    Effect.gen(function* () {
      const { gh, result } = yield* checkRelease(tag, options);
      expect(result).toMatchObject({ _tag: "Failure", failure: { _tag: "ReleaseError", reason } });
      expect(gh).toEqual([]);
    }),
  );
});

layer(Node.layer)("preview-version", (it) => {
  const identity = {
    GIT_AUTHOR_EMAIL: "studio@example.test",
    GIT_AUTHOR_NAME: "Studio",
    GIT_COMMITTER_EMAIL: "studio@example.test",
    GIT_COMMITTER_NAME: "Studio",
    GIT_CONFIG_GLOBAL: devNull,
    GIT_CONFIG_NOSYSTEM: "1",
  };
  const repository = Effect.gen(function* () {
    const fs = yield* FileSystem.FileSystem;
    const cwd = yield* fs.makeTempDirectoryScoped({ prefix: "preview-version-" });
    const git = (...args: ReadonlyArray<string>) =>
      Process.read("git", args, { cwd, env: identity });
    yield* git("init", "--quiet");
    return {
      cwd,
      commit: git("commit", "--quiet", "--allow-empty", "--message", "change").pipe(
        Effect.andThen(git("rev-parse", "HEAD")),
      ),
      tag: (tag: string, target: string) =>
        git("tag", "--annotate", tag, "--message", "release", target),
    };
  });

  it.effect(
    "preview versions increase across releases and keep their number once tagged",
    ({ expect }) =>
      Effect.gen(function* () {
        const git = yield* repository;
        yield* git.tag("v0.2.3", yield* git.commit);
        const first = yield* git.commit;
        const candidate = yield* git.commit;
        const beforeTag = yield* previewVersion(candidate, git.cwd);
        yield* git.tag("v0.2.4", candidate);
        const afterRelease = yield* git.commit;
        expect([
          yield* previewVersion(first, git.cwd),
          beforeTag,
          yield* previewVersion(candidate, git.cwd),
          yield* previewVersion(afterRelease, git.cwd),
        ]).toEqual(["0.2.4.dev1", "0.2.4.dev2", "0.2.4.dev2", "0.2.5.dev1"]);
      }),
  );

  it.effect("a preview version counts from the previous final release", ({ expect }) =>
    Effect.gen(function* () {
      const git = yield* repository;
      yield* git.tag("v0.2.3", yield* git.commit);
      yield* git.tag("v0.2.4-rc1", yield* git.commit);
      expect(yield* previewVersion(yield* git.commit, git.cwd)).toBe("0.2.4.dev2");
    }),
  );

  it.effect("a preview version requires a previous release", ({ expect }) =>
    Effect.gen(function* () {
      const git = yield* repository;
      yield* git.commit;
      const error = yield* Effect.flip(previewVersion(yield* git.commit, git.cwd));
      expect(error).toMatchObject({ _tag: "NoReleaseTag" });
    }),
  );
});

layer(Node.layer)("publish-preview", (it) => {
  const repository = "marimo-team/marimo-studio";
  const downloads = `https://github.com/${repository}/releases/download/preview`;
  const wheel = (version: string) => `marimo_studio-${version}-py3-none-any.whl`;
  const install = (version: string) =>
    `uv tool install "marimo-studio @ ${downloads}/${wheel(version)}"`;

  interface Release {
    assets: Array<string>;
    notes: string;
    prerelease: boolean;
    target: string;
  }
  interface GitHub {
    release: Release | undefined;
    comments: Array<{ readonly pull: string; readonly body: string }>;
  }

  /** The `preview` release and pull request comments as GitHub would keep them. */
  const fakeGitHub = (assets?: ReadonlyArray<string>) => {
    const state: GitHub = {
      release:
        assets === undefined
          ? undefined
          : { assets: [...assets], notes: "", prerelease: true, target: commit },
      comments: [],
    };
    const fake = fakeSpawner((argv) => {
      const [, area, action, ...rest] = argv;
      const release = state.release;
      if (area === "release" && action === "view") {
        if (release === undefined) {
          return { exitCode: 1, stderr: "release not found\n" };
        }
        return { stdout: JSON.stringify({ assets: release.assets.map((name) => ({ name })) }) };
      }
      if (area === "release" && action === "create") {
        state.release = {
          assets: [],
          notes: rest[rest.indexOf("--notes") + 1] ?? "",
          prerelease: rest.includes("--prerelease"),
          target: rest[rest.indexOf("--target") + 1] ?? "",
        };
        return {};
      }
      if (release !== undefined && area === "release" && action === "upload") {
        release.assets.push((rest[1] ?? "").split("/").at(-1) ?? "");
        return {};
      }
      if (release !== undefined && area === "release" && action === "edit") {
        release.notes = rest[2] ?? "";
        return {};
      }
      if (release !== undefined && area === "release" && action === "delete-asset") {
        release.assets = release.assets.filter((name) => name !== rest[1]);
        return {};
      }
      if (area === "api" && action === `repos/${repository}/commits/${commit}/pulls`) {
        return { stdout: JSON.stringify([{ number: 42, merged_at: "2026-11-01T00:00:00Z" }]) };
      }
      if (area === "api" && rest.at(-1) === `repos/${repository}/issues/42/comments`) {
        return { stdout: JSON.stringify([state.comments.map(({ body }) => ({ body }))]) };
      }
      if (area === "pr" && action === "comment") {
        state.comments.push({ pull: rest[0] ?? "", body: rest[2] ?? "" });
        return {};
      }
      return { exitCode: 90, stderr: `unexpected command: ${argv.join(" ")}` };
    });
    const publish = (version: string) =>
      fake.run(
        Effect.result(
          publishPreview(`dist/${wheel(version)}`, commit, repository, "https://github.com"),
        ),
      );
    return { state, publish };
  };

  it.effect("the first preview creates the release and announces the wheel", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub();
      expect(yield* github.publish("0.2.4.dev14")).toMatchObject({ _tag: "Success" });
      expect(github.state.release).toMatchObject({
        prerelease: true,
        target: commit,
        assets: [wheel("0.2.4.dev14")],
      });
      expect(github.state.release?.notes).toContain(install("0.2.4.dev14"));
      expect(github.state.release?.notes).toContain(
        `# dependencies = ["marimo-studio @ ${downloads}/${wheel("0.2.4.dev14")}"]`,
      );
      expect(github.state.comments).toHaveLength(1);
      expect(github.state.comments[0]).toMatchObject({ pull: "42" });
      expect(github.state.comments[0]?.body).toContain(install("0.2.4.dev14"));
    }),
  );

  it.effect("the release notes describe the newest wheel", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub();
      yield* github.publish("0.2.4.dev15");
      yield* github.publish("0.2.4.dev9");
      expect(github.state.release?.assets.toSorted()).toEqual([
        wheel("0.2.4.dev15"),
        wheel("0.2.4.dev9"),
      ]);
      expect(github.state.release?.notes).toContain(install("0.2.4.dev15"));
      expect(github.state.release?.notes).not.toContain(wheel("0.2.4.dev9"));
    }),
  );

  it.effect("the release keeps the newest thirty wheels", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub(
        Array.from({ length: 30 }, (_, index) => wheel(`0.2.4.dev${index + 1}`)),
      );
      yield* github.publish("0.2.4.dev31");
      const assets = github.state.release?.assets ?? [];
      expect(assets).toHaveLength(30);
      expect(assets).not.toContain(wheel("0.2.4.dev1"));
      expect(assets).toContain(wheel("0.2.4.dev31"));
    }),
  );

  it.effect("republishing a preview keeps one wheel and one announcement", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub();
      yield* github.publish("0.2.4.dev14");
      expect(yield* github.publish("0.2.4.dev14")).toMatchObject({ _tag: "Success" });
      expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14")]);
      expect(github.state.comments).toHaveLength(1);
    }),
  );

  it.effect("a rerun announces an uploaded wheel the pull request missed", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub([wheel("0.2.4.dev14")]);
      yield* github.publish("0.2.4.dev14");
      expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14")]);
      expect(github.state.comments).toHaveLength(1);
      expect(github.state.comments[0]?.body).toContain(`${downloads}/${wheel("0.2.4.dev14")}`);
    }),
  );

  it.effect("a release wheel is not published as a preview", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub();
      expect(yield* github.publish("0.2.4")).toMatchObject({
        _tag: "Failure",
        failure: { _tag: "NotPreviewWheel", wheel: wheel("0.2.4") },
      });
      expect(github.state.release).toBeUndefined();
    }),
  );
});
