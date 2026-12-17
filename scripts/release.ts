/** Check releases, and number and publish preview builds. @module */
import { Config, Console, Effect, FileSystem, Path, Schema } from "effect";
import { Argument, Command } from "effect/cli";

import * as Checkout from "./lib/Checkout.ts";
import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";
import { root } from "./lib/Repository.ts";

/** The `main` workflows that must pass for a commit before it is published. */
export const requiredWorkflows = [
  { label: "CI", file: "ci.yml" },
  { label: "Platform acceptance", file: "platforms.yml" },
  { label: "Documentation", file: "pages.yml" },
] as const;

/** Preview wheels the `preview` release keeps, newest first. */
export const retainedPreviews = 30;

const finalTag = /^v(\d+)\.(\d+)\.(\d+)$/;
const previewWheel = /^marimo_studio-(\d+\.\d+\.\d+\.dev\d+)-py3-none-any\.whl$/;

export class ReleaseError extends Schema.TaggedError<ReleaseError>()("ReleaseError", {
  reason: Schema.Literals(["tag", "version", "notes", "annotation", "commit", "ancestry"]),
  detail: Schema.String,
}) {
  override get message(): string {
    return this.detail;
  }
}

export class WorkflowNotPassed extends Schema.TaggedError<WorkflowNotPassed>()(
  "WorkflowNotPassed",
  {
    workflow: Schema.String,
    commit: Schema.String,
    run: Schema.optionalKey(
      Schema.Struct({ id: Schema.Int, result: Schema.String, url: Schema.String }),
    ),
  },
) {
  override get message(): string {
    if (this.run === undefined) {
      return `No ${this.workflow} run found for ${this.commit}.`;
    }
    return (
      `${this.workflow} must pass for ${this.commit}. Current result: ${this.run.result}\n` +
      `Run: ${this.run.url}\nWatch with: gh run watch ${this.run.id} --exit-status`
    );
  }
}

export class NoReleaseTag extends Schema.TaggedError<NoReleaseTag>()("NoReleaseTag", {
  commit: Schema.String,
}) {
  override get message(): string {
    return `No vX.Y.Z release tag precedes ${this.commit}. Fetch tags and full history, then retry.`;
  }
}

export class NotPreviewWheel extends Schema.TaggedError<NotPreviewWheel>()("NotPreviewWheel", {
  wheel: Schema.String,
}) {
  override get message(): string {
    return `Expected a marimo-studio preview wheel: ${this.wheel}`;
  }
}

const Runs = Schema.fromJsonString(
  Schema.Array(
    Schema.Struct({
      databaseId: Schema.Int,
      status: Schema.String,
      conclusion: Schema.String,
      url: Schema.String,
    }),
  ),
);
const Release = Schema.fromJsonString(
  Schema.Struct({ assets: Schema.Array(Schema.Struct({ name: Schema.String })) }),
);
const Pulls = Schema.fromJsonString(
  Schema.Array(Schema.Struct({ number: Schema.Int, merged_at: Schema.NullOr(Schema.String) })),
);
const CommentPages = Schema.fromJsonString(
  Schema.Array(Schema.Array(Schema.Struct({ body: Schema.String }))),
);

/** Require every workflow in `requiredWorkflows` to have passed for `commit` on `main`. */
export const requireChecks = Effect.fnUntraced(function* (commit: string) {
  for (const { label, file } of requiredWorkflows) {
    const output = yield* Process.read("gh", [
      "run",
      "list",
      "--workflow",
      file,
      "--branch",
      "main",
      "--commit",
      commit,
      "--event",
      "push",
      "--limit",
      "1",
      "--json",
      "databaseId,status,conclusion,url",
    ]);
    const run = (yield* Schema.decodeEffect(Runs)(output)).at(0);
    if (run === undefined) {
      return yield* WorkflowNotPassed.make({ workflow: label, commit });
    }
    if (run.status !== "completed" || run.conclusion !== "success") {
      return yield* WorkflowNotPassed.make({
        workflow: label,
        commit,
        run: {
          id: run.databaseId,
          result: `${run.status}/${run.conclusion || "pending"}`,
          url: run.url,
        },
      });
    }
    yield* Console.log(`${label}: ${run.url}`);
  }
});

/**
 * Check the release tag `tag` in the checkout at `root`: final-version form,
 * the package version, release notes, annotation, the workflow commit `sha`,
 * ancestry on `origin/main`, and the required workflows.
 */
export const checkTag = Effect.fnUntraced(function* (tag: string, sha: string, root: string) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  if (!finalTag.test(tag)) {
    return yield* ReleaseError.make({
      reason: "tag",
      detail: `Release tag must use final-version form vX.Y.Z: ${tag}`,
    });
  }
  const version = yield* Process.read("uv", ["version", "--package", "marimo-studio", "--short"], {
    cwd: root,
  });
  if (`v${version}` !== tag) {
    return yield* ReleaseError.make({
      reason: "version",
      detail: `Package version ${version} does not match tag ${tag}`,
    });
  }
  const notes = path.join(root, ".github", "release-notes", `${tag}.md`);
  if (!(yield* fs.exists(notes)) || (yield* fs.stat(notes)).size === 0n) {
    return yield* ReleaseError.make({
      reason: "notes",
      detail: `Release notes are missing or empty: ${notes}`,
    });
  }
  const ref = `refs/tags/${tag}`;
  if ((yield* Process.read("git", ["cat-file", "-t", ref], { cwd: root })) !== "tag") {
    return yield* ReleaseError.make({
      reason: "annotation",
      detail: `Release tag ${tag} must be annotated`,
    });
  }
  const commit = yield* Process.read("git", ["rev-list", "-n", "1", ref], { cwd: root });
  if (commit !== sha) {
    return yield* ReleaseError.make({
      reason: "commit",
      detail: `Release workflow SHA ${sha} does not match tag commit ${commit}`,
    });
  }
  const onMain = yield* Process.read(
    "git",
    ["merge-base", "--is-ancestor", commit, "origin/main"],
    { cwd: root },
  ).pipe(
    Effect.as(true),
    Effect.catchTag("CommandFailed", (error) =>
      error.exitCode === 1 ? Effect.succeed(false) : Effect.fail(error),
    ),
  );
  if (!onMain) {
    return yield* ReleaseError.make({
      reason: "ancestry",
      detail: `Release commit ${commit} is not on origin/main. Fetch origin/main and tag a merged commit.`,
    });
  }
  yield* requireChecks(commit);
});

/**
 * The preview version of `commit`: the patch after the previous final tag,
 * with `.devN` counting commits since that tag. The count starts from the
 * commit's parent, so a commit keeps its preview version after it is tagged.
 */
export const previewVersion = Effect.fnUntraced(function* (commit: string, cwd?: string) {
  const tags = yield* Process.read(
    "git",
    ["tag", "--merged", `${commit}^`, "--list", "v*", "--sort=-v:refname"],
    { cwd },
  );
  const match = tags
    .split("\n")
    .map((tag) => finalTag.exec(tag))
    .find((found) => found !== null);
  if (match === undefined || match === null) {
    return yield* NoReleaseTag.make({ commit });
  }
  const [base, major, minor, patch] = match;
  const count = yield* Process.read("git", ["rev-list", "--count", `${base}..${commit}`], { cwd });
  return `${major}.${minor}.${Number(patch) + 1}.dev${count}`;
});

const numbers = (name: string) => (name.match(/\d+/g) ?? []).map(Number);
const newestFirst = (left: string, right: string) => {
  const [a, b] = [numbers(right), numbers(left)];
  for (let index = 0; index < Math.max(a.length, b.length); index += 1) {
    const difference = (a[index] ?? 0) - (b[index] ?? 0);
    if (difference !== 0) {
      return difference;
    }
  }
  return 0;
};

const previewNotes = (options: {
  readonly version: string;
  readonly commit: string;
  readonly name: string;
  readonly wheelUrl: string;
  readonly commitUrl: string;
  readonly repository: string;
}) => `Wheels built from \`main\` after CI, Platform acceptance, and GitHub Pages pass. The newest is marimo-studio \`${options.version}\` from [\`${options.commit.slice(0, 7)}\`](${options.commitUrl}).

Install it as a tool:

\`\`\`console
uv tool install "marimo-studio @ ${options.wheelUrl}"
\`\`\`

Or declare it in a notebook's inline script metadata:

\`\`\`python
# /// script
# dependencies = ["marimo-studio @ ${options.wheelUrl}"]
# ///
\`\`\`

Sandboxed kernels install Studio from the same URL. This release keeps the newest ${retainedPreviews} wheels. Install \`marimo-studio\` from PyPI for released versions.

Check that a wheel was built by this repository:

\`\`\`console
gh attestation verify ${options.name} -R ${options.repository}
\`\`\`
`;

const previewAssets = Effect.fnUntraced(function* () {
  const output = yield* Process.read("gh", ["release", "view", "preview", "--json", "assets"]);
  return (yield* Schema.decodeEffect(Release)(output)).assets.map(({ name }) => name);
});

/**
 * Publish `wheel`, built from `commit`, to the `preview` release of
 * `repository`. Only the newest wheel rewrites the release notes, because
 * workflows can finish out of merge order. The merged pull request of
 * `commit` gets one comment with the install command.
 */
export const publishPreview = Effect.fnUntraced(function* (
  wheel: string,
  commit: string,
  repository: string,
  server: string,
) {
  const path = yield* Path.Path;
  const name = path.basename(wheel);
  const version = previewWheel.exec(name)?.[1];
  if (version === undefined) {
    return yield* NotPreviewWheel.make({ wheel: name });
  }
  const releaseUrl = `${server}/${repository}/releases/tag/preview`;
  const wheelUrl = `${server}/${repository}/releases/download/preview/${name}`;

  // The tag ruleset keeps tags immutable, so the preview tag stays on the
  // commit that created the release. Download URLs depend on the tag name only.
  const published = yield* previewAssets().pipe(
    Effect.catchTag("CommandFailed", (error) =>
      error.stderr.includes("release not found") ? Effect.undefined : Effect.fail(error),
    ),
  );
  if (published === undefined) {
    yield* Process.read("gh", [
      "release",
      "create",
      "preview",
      "--prerelease",
      "--target",
      commit,
      "--title",
      "Preview builds",
      "--notes",
      "Wheels built from main.",
    ]);
  }
  if (published?.includes(name) === true) {
    yield* Console.log(`${name} is already published.`);
  } else {
    yield* Process.read("gh", ["release", "upload", "preview", wheel]);
  }

  const wheels = (yield* previewAssets())
    .filter((asset) => asset.startsWith("marimo_studio-") && asset.endsWith(".whl"))
    .toSorted(newestFirst);
  if (wheels[0] === name) {
    const notes = previewNotes({
      version,
      commit,
      name,
      wheelUrl,
      commitUrl: `${server}/${repository}/commit/${commit}`,
      repository,
    });
    yield* Process.read("gh", ["release", "edit", "preview", "--notes", notes]);
  }
  for (const stale of wheels.slice(retainedPreviews)) {
    yield* Process.read("gh", ["release", "delete-asset", "preview", stale, "--yes"]);
  }

  const pulls = yield* Schema.decodeEffect(Pulls)(
    yield* Process.read("gh", ["api", `repos/${repository}/commits/${commit}/pulls`]),
  );
  const pull = pulls.find(({ merged_at }) => merged_at !== null);
  if (pull !== undefined) {
    const pages = yield* Schema.decodeEffect(CommentPages)(
      yield* Process.read("gh", [
        "api",
        "--paginate",
        "--slurp",
        `repos/${repository}/issues/${pull.number}/comments`,
      ]),
    );
    if (!pages.flat().some(({ body }) => body.includes(wheelUrl))) {
      const body =
        `marimo-studio \`${version}\` from this pull request is available as a [preview build](${releaseUrl}):\n\n` +
        `\`\`\`console\nuv tool install "marimo-studio @ ${wheelUrl}"\n\`\`\``;
      yield* Process.read("gh", ["pr", "comment", String(pull.number), "--body", body]);
    }
  }
  yield* Console.log(`Published ${wheelUrl}`);
});

const commit = Argument.String("commit").pipe(
  Argument.withDescription("The 40-character commit SHA."),
  Argument.withSchema(Checkout.Sha),
);

export const command = Command.make("release").pipe(
  Command.withDescription("Check releases, and number and publish preview builds."),
  Command.withSubcommands([
    Command.make("check-tag", {}, () =>
      Effect.gen(function* () {
        const tag = yield* Config.String("GITHUB_REF_NAME");
        const sha = yield* Config.String("GITHUB_SHA");
        yield* checkTag(tag, sha, root);
      }),
    ).pipe(
      Command.withDescription(
        "Check the release tag in GITHUB_REF_NAME for the workflow commit GITHUB_SHA.",
      ),
    ),
    Command.make("require-checks", { commit }, ({ commit }) => requireChecks(commit)).pipe(
      Command.withDescription(
        "Require CI, Platform acceptance, and Documentation to pass on main.",
      ),
    ),
    Command.make("preview-version", { commit }, ({ commit }) =>
      previewVersion(commit).pipe(Effect.flatMap(Console.log)),
    ).pipe(Command.withDescription("Print the preview version of a commit.")),
    Command.make(
      "publish-preview",
      {
        wheel: Argument.File("wheel", { mustExist: true }).pipe(
          Argument.withDescription("The preview wheel to publish."),
        ),
        commit,
      },
      ({ wheel, commit }) =>
        Effect.gen(function* () {
          const repository = yield* Config.String("GH_REPO");
          const server = yield* Config.String("GITHUB_SERVER_URL").pipe(
            Config.withDefault("https://github.com"),
          );
          yield* publishPreview(wheel, commit, repository, server);
        }),
    ).pipe(Command.withDescription("Upload a preview wheel to the preview release of GH_REPO.")),
  ]),
);

if (import.meta.main) {
  Node.main(command);
}
