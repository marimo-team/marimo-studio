import { layer } from "@effect/vitest";
import { Effect, FileSystem, Sink, Stream } from "effect";
import { ChildProcess, ChildProcessSpawner } from "effect/process";
import { devNull } from "node:os";

import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import { expirePreview, previewVersion, publishPreview, requireChecks } from "./release.ts";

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
        const beforeTag = yield* previewVersion(candidate, { cwd: git.cwd });
        yield* git.tag("v0.2.4", candidate);
        const afterRelease = yield* git.commit;
        expect([
          yield* previewVersion(first, { cwd: git.cwd }),
          beforeTag,
          yield* previewVersion(candidate, { cwd: git.cwd }),
          yield* previewVersion(afterRelease, { cwd: git.cwd }),
        ]).toEqual(["0.2.4.dev1", "0.2.4.dev2", "0.2.4.dev2", "0.2.5.dev1"]);
      }),
  );

  it.effect("a preview version counts from the previous final release", ({ expect }) =>
    Effect.gen(function* () {
      const git = yield* repository;
      yield* git.tag("v0.2.3", yield* git.commit);
      yield* git.tag("v0.2.4-rc1", yield* git.commit);
      expect(yield* previewVersion(yield* git.commit, { cwd: git.cwd })).toBe("0.2.4.dev2");
    }),
  );

  it.effect("a pull request build numbers its preview by pull request and run", ({ expect }) =>
    Effect.gen(function* () {
      const git = yield* repository;
      yield* git.tag("v0.2.3", yield* git.commit);
      yield* git.commit;
      const head = yield* git.commit;
      expect(
        yield* previewVersion(head, { cwd: git.cwd, pullRequest: { number: 243, run: 17 } }),
      ).toBe("0.2.4a243.dev17");
    }),
  );

  it.effect("a preview version requires a previous release", ({ expect }) =>
    Effect.gen(function* () {
      const git = yield* repository;
      yield* git.commit;
      const error = yield* Effect.flip(previewVersion(yield* git.commit, { cwd: git.cwd }));
      expect(error).toMatchObject({ _tag: "NoReleaseTag" });
    }),
  );
});

layer(Node.layer)("preview publication", (it) => {
  const repository = "marimo-team/marimo-studio";
  const downloads = `https://github.com/${repository}/releases/download/preview`;
  const wheel = (version: string) => `marimo_studio-${version}-py3-none-any.whl`;
  const install = (version: string) =>
    `uv tool install "marimo-studio @ ${downloads}/${wheel(version)}"`;
  const bot = "github-actions[bot]";
  const marker = "<!-- marimo-studio-preview -->";

  interface Release {
    assets: Array<string>;
    notes: string;
    prerelease: boolean;
    target: string;
  }
  interface Comment {
    readonly id: number;
    readonly pull: number;
    readonly login: string;
    body: string;
  }
  interface Pull {
    state: "open" | "closed";
    merged: boolean;
    head: string;
    base: string;
  }
  interface GitHub {
    release: Release | undefined;
    comments: Array<Comment>;
    pulls: Map<number, Pull>;
  }

  /** The `preview` release, pull requests, and their comments as GitHub would keep them. */
  const fakeGitHub = (assets?: ReadonlyArray<string>) => {
    const state: GitHub = {
      release:
        assets === undefined
          ? undefined
          : { assets: [...assets], notes: "main notes", prerelease: true, target: commit },
      comments: [],
      pulls: new Map([[42, { state: "closed", merged: true, head: "b".repeat(40), base: "main" }]]),
    };
    const fake = fakeSpawner((argv) => {
      const [, area, action, ...rest] = argv;
      const release = state.release;
      const endpoint = area === "api" ? argv.find((arg) => arg.startsWith("repos/")) : undefined;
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
      if (endpoint === `repos/${repository}/commits/${commit}/pulls`) {
        return {
          stdout: JSON.stringify([
            { number: 42, merged_at: "2026-11-01T00:00:00Z", base: { ref: "main" } },
          ]),
        };
      }
      const pullState = /^repos\/[^/]+\/[^/]+\/pulls\/(\d+)$/.exec(endpoint ?? "");
      const pull = state.pulls.get(Number(pullState?.[1]));
      if (pull !== undefined) {
        return {
          stdout: JSON.stringify({
            state: pull.state,
            merged: pull.merged,
            head: { sha: pull.head },
            base: { ref: pull.base },
          }),
        };
      }
      const listed = /^repos\/[^/]+\/[^/]+\/issues\/(\d+)\/comments$/.exec(endpoint ?? "");
      if (listed !== null) {
        const page = state.comments
          .filter((comment) => comment.pull === Number(listed[1]))
          .map(({ id, body, login }) => ({ id, body, user: { login } }));
        return { stdout: JSON.stringify([page]) };
      }
      const edited = /^repos\/[^/]+\/[^/]+\/issues\/comments\/(\d+)$/.exec(endpoint ?? "");
      const comment = state.comments.find(({ id }) => id === Number(edited?.[1]));
      if (comment !== undefined && argv.includes("PATCH")) {
        comment.body = (argv[argv.indexOf("--raw-field") + 1] ?? "").replace(/^body=/, "");
        return {};
      }
      if (area === "pr" && action === "comment") {
        state.comments.push({
          id: state.comments.length + 1,
          pull: Number(rest[0]),
          login: bot,
          body: rest[2] ?? "",
        });
        return {};
      }
      return { exitCode: 90, stderr: `unexpected command: ${argv.join(" ")}` };
    });
    const publish = (version: string, pullRequest?: number) =>
      fake.run(
        Effect.result(
          publishPreview(
            `dist/${wheel(version)}`,
            commit,
            repository,
            "https://github.com",
            pullRequest,
          ),
        ),
      );
    const expire = (pullRequest: number) =>
      fake.run(Effect.result(expirePreview(pullRequest, repository)));
    const openPull = (number: number, head = commit) => {
      state.pulls.set(number, { state: "open", merged: false, head, base: "main" });
    };
    const commentsOn = (pull: number) => state.comments.filter((comment) => comment.pull === pull);
    return { state, publish, expire, openPull, commentsOn };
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
      expect(github.commentsOn(42)).toHaveLength(1);
      expect(github.commentsOn(42)[0]?.body).toContain(install("0.2.4.dev14"));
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

  it.effect("the release keeps the newest thirty wheels from main", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub([
        ...Array.from({ length: 30 }, (_, index) => wheel(`0.2.4.dev${index + 1}`)),
        wheel("0.2.4a7.dev3"),
      ]);
      yield* github.publish("0.2.4.dev31");
      const assets = github.state.release?.assets ?? [];
      expect(assets).toHaveLength(31);
      expect(assets).not.toContain(wheel("0.2.4.dev1"));
      expect(assets).toContain(wheel("0.2.4.dev31"));
      expect(assets).toContain(wheel("0.2.4a7.dev3"));
    }),
  );

  it.effect(
    "a preview older than the newest thirty is removed without an announcement",
    ({ expect }) =>
      Effect.gen(function* () {
        const github = fakeGitHub(
          Array.from({ length: 30 }, (_, index) => wheel(`0.2.4.dev${index + 11}`)),
        );
        expect(yield* github.publish("0.2.4.dev9")).toMatchObject({ _tag: "Success" });
        expect(github.state.release?.assets).toHaveLength(30);
        expect(github.state.release?.assets).not.toContain(wheel("0.2.4.dev9"));
        expect(github.state.comments).toEqual([]);
      }),
  );

  it.effect("republishing a preview keeps one wheel and one announcement", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub();
      yield* github.publish("0.2.4.dev14");
      expect(yield* github.publish("0.2.4.dev14")).toMatchObject({ _tag: "Success" });
      expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14")]);
      expect(github.commentsOn(42)).toHaveLength(1);
    }),
  );

  it.effect("a rerun announces an uploaded wheel the pull request missed", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub([wheel("0.2.4.dev14")]);
      yield* github.publish("0.2.4.dev14");
      expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14")]);
      expect(github.commentsOn(42)).toHaveLength(1);
      expect(github.commentsOn(42)[0]?.body).toContain(`${downloads}/${wheel("0.2.4.dev14")}`);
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

  it.effect(
    "a pull request preview joins the release and comments without rewriting the notes",
    ({ expect }) =>
      Effect.gen(function* () {
        const github = fakeGitHub([wheel("0.2.4.dev14")]);
        github.openPull(7);
        expect(yield* github.publish("0.2.4a7.dev3", 7)).toMatchObject({ _tag: "Success" });
        expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14"), wheel("0.2.4a7.dev3")]);
        expect(github.state.release?.notes).toBe("main notes");
        expect(github.commentsOn(7)).toHaveLength(1);
        const body = github.commentsOn(7)[0]?.body ?? "";
        expect(body.startsWith(marker)).toBe(true);
        const url = `${downloads}/${wheel("0.2.4a7.dev3")}`;
        expect(body).toContain(install("0.2.4a7.dev3"));
        expect(body).toContain(`# dependencies = ["marimo-studio @ ${url}"]`);
        expect(body).toContain(`[tool.uv.sources]\nmarimo-studio = { url = "${url}" }`);
        expect(body).toContain(
          `uvx --from "marimo-studio @ ${url}" marimo-studio status --target notebook.py --studio invoked`,
        );
        expect(body).toContain("expires when the pull request closes");
      }),
  );

  it.effect("each push replaces the pull request's wheel and edits its one comment", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub([wheel("0.2.4.dev14")]);
      github.openPull(7);
      yield* github.publish("0.2.4a7.dev3", 7);
      yield* github.publish("0.2.4a7.dev4", 7);
      expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14"), wheel("0.2.4a7.dev4")]);
      expect(github.commentsOn(7)).toHaveLength(1);
      expect(github.commentsOn(7)[0]?.body).toContain(install("0.2.4a7.dev4"));
    }),
  );

  it.effect(
    "a preview of a head the pull request moved past or a superseded run is skipped",
    ({ expect }) =>
      Effect.gen(function* () {
        const github = fakeGitHub([wheel("0.2.4.dev14"), wheel("0.2.4a8.dev6")]);
        github.openPull(7, "c".repeat(40));
        github.openPull(8);
        yield* github.publish("0.2.4a7.dev3", 7);
        yield* github.publish("0.2.4a8.dev5", 8);
        expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14"), wheel("0.2.4a8.dev6")]);
        expect(github.state.comments).toEqual([]);
      }),
  );

  it.effect("a wheel publishes only on its own channel", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub([wheel("0.2.4.dev14")]);
      github.openPull(7);
      expect(yield* github.publish("0.2.4a7.dev3")).toMatchObject({
        _tag: "Failure",
        failure: { _tag: "PreviewMismatch" },
      });
      expect(yield* github.publish("0.2.4.dev15", 7)).toMatchObject({
        _tag: "Failure",
        failure: { _tag: "PreviewMismatch", pullRequest: 7 },
      });
      expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14")]);
    }),
  );

  it.effect(
    "the main build of a merged pull request takes over its comment and its wheels",
    ({ expect }) =>
      Effect.gen(function* () {
        const github = fakeGitHub([wheel("0.2.4.dev13"), wheel("0.2.4a42.dev5")]);
        github.state.comments.push({ id: 1, pull: 42, login: bot, body: `${marker}\n\nold\n` });
        yield* github.publish("0.2.4.dev14");
        expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev13"), wheel("0.2.4.dev14")]);
        expect(github.commentsOn(42)).toHaveLength(1);
        const body = github.commentsOn(42)[0]?.body ?? "";
        expect(body).toContain(install("0.2.4.dev14"));
        expect(body).not.toContain("expires");
      }),
  );

  it.effect("closing a pull request expires its preview", ({ expect }) =>
    Effect.gen(function* () {
      const github = fakeGitHub([wheel("0.2.4.dev14")]);
      github.openPull(7);
      yield* github.publish("0.2.4a7.dev3", 7);
      github.state.pulls.set(7, { state: "closed", merged: false, head: commit, base: "main" });
      expect(yield* github.expire(7)).toMatchObject({ _tag: "Success" });
      expect(github.state.release?.assets).toEqual([wheel("0.2.4.dev14")]);
      expect(github.commentsOn(7)).toHaveLength(1);
      expect(github.commentsOn(7)[0]?.body).toBe(
        `${marker}\n\nThe preview of this pull request has expired.\n`,
      );
    }),
  );

  it.effect(
    "a pull request merged into main keeps its preview, one merged into a stack expires",
    ({ expect }) =>
      Effect.gen(function* () {
        const github = fakeGitHub([wheel("0.2.4a7.dev3"), wheel("0.2.4a9.dev2")]);
        github.state.pulls.set(7, { state: "closed", merged: true, head: commit, base: "main" });
        github.state.pulls.set(9, {
          state: "closed",
          merged: true,
          head: commit,
          base: "pgy/studio-1-host-protocol",
        });
        yield* github.expire(7);
        yield* github.expire(9);
        expect(github.state.release?.assets).toEqual([wheel("0.2.4a7.dev3")]);
      }),
  );
});
