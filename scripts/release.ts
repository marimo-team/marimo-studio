/** Check releases, and number and publish preview builds. @module */
import { Config, Console, Effect, Option, Path, Schema } from "effect";
import { Argument, Command, Flag } from "effect/cli";

import * as Checkout from "./lib/Checkout.ts";
import * as Node from "./lib/Node.ts";
import * as Process from "./lib/Process.ts";

/** The `main` workflows that must pass for a commit before it is published. */
export const requiredWorkflows = [
  { label: "CI", file: "ci.yml" },
  { label: "Platform acceptance", file: "platforms.yml" },
  { label: "Documentation", file: "pages.yml" },
] as const;

/** Preview wheels the `preview` release keeps, newest first. */
export const retainedPreviews = 30;

const finalTag = /^v(\d+)\.(\d+)\.(\d+)$/;
const previewWheel = /^marimo_studio-(\d+\.\d+\.\d+(?:a[1-9]\d*)?\.dev\d+)-py3-none-any\.whl$/;
/** Starts the one comment that carries a pull request's preview. */
const marker = "<!-- marimo-studio-preview -->";

/** The pull request and CI run of a pull request preview such as `0.4.3a243.dev17`. */
const pullRequestBuild = (version: string) => {
  const match = /a(\d+)\.dev(\d+)$/.exec(version);
  return match === null ? undefined : { pull: Number(match[1]), run: Number(match[2]) };
};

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

export class PreviewMismatch extends Schema.TaggedError<PreviewMismatch>()("PreviewMismatch", {
  wheel: Schema.String,
  pullRequest: Schema.optionalKey(Schema.Int),
}) {
  override get message(): string {
    return this.pullRequest === undefined
      ? `${this.wheel} is a pull request preview, so main cannot publish it.`
      : `${this.wheel} is not a preview of pull request #${this.pullRequest}.`;
  }
}

export class PartialBuild extends Schema.TaggedError<PartialBuild>()("PartialBuild", {}) {
  override get message(): string {
    return "A pull request build needs both --pull-request and --run.";
  }
}

export class NoPreviewRelease extends Schema.TaggedError<NoPreviewRelease>()("NoPreviewRelease", {
  repository: Schema.String,
}) {
  override get message(): string {
    return `${this.repository} has no preview release. A main preview creates it.`;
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
  Schema.Array(
    Schema.Struct({
      number: Schema.Int,
      merged_at: Schema.NullOr(Schema.String),
      base: Schema.Struct({ ref: Schema.String }),
    }),
  ),
);
const PullRequest = Schema.fromJsonString(
  Schema.Struct({
    state: Schema.String,
    merged: Schema.Boolean,
    head: Schema.Struct({ sha: Schema.String }),
    base: Schema.Struct({ ref: Schema.String }),
  }),
);
const CommentPages = Schema.fromJsonString(
  Schema.Array(
    Schema.Array(
      Schema.Struct({
        id: Schema.Int,
        body: Schema.String,
        user: Schema.Struct({ login: Schema.String }),
      }),
    ),
  ),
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
 * The preview version of `commit`: the patch after the previous final tag,
 * with `.devN` counting commits since that tag. The count starts from the
 * commit's parent, so a commit keeps its preview version after it is tagged.
 * A pull request build is `X.Y.Za<pull>.dev<run>` instead, which sorts
 * below the next release and apart from main's builds.
 */
export const previewVersion = Effect.fnUntraced(function* (
  commit: string,
  options: {
    readonly cwd?: string;
    readonly pullRequest?: { readonly number: number; readonly run: number } | undefined;
  } = {},
) {
  const { cwd, pullRequest } = options;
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
  const release = `${major}.${minor}.${Number(patch) + 1}`;
  if (pullRequest !== undefined) {
    return `${release}a${pullRequest.number}.dev${pullRequest.run}`;
  }
  const count = yield* Process.read("git", ["rev-list", "--count", `${base}..${commit}`], { cwd });
  return `${release}.dev${count}`;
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

/** How to install a preview wheel, declare it, and try it against a project. */
const previewUsage = (wheelUrl: string) => `\`\`\`console
uv tool install "marimo-studio @ ${wheelUrl}"
\`\`\`

Declare it in a notebook's inline script metadata:

\`\`\`python
# /// script
# dependencies = ["marimo-studio @ ${wheelUrl}"]
# ///
\`\`\`

Or in a uv project's \`pyproject.toml\`, then run \`uv lock\`:

\`\`\`toml
[project]
dependencies = ["marimo-studio"]

[tool.uv.sources]
marimo-studio = { url = "${wheelUrl}" }
\`\`\`

Try it against a project without changing the project's pins:

\`\`\`console
uvx --from "marimo-studio @ ${wheelUrl}" marimo-studio status --target notebook.py --studio invoked
\`\`\``;

const previewNotes = (options: {
  readonly version: string;
  readonly commit: string;
  readonly name: string;
  readonly wheelUrl: string;
  readonly commitUrl: string;
  readonly repository: string;
}) => `Wheels built from \`main\` after CI, Platform acceptance, and GitHub Pages pass. The newest is marimo-studio \`${options.version}\` from [\`${options.commit.slice(0, 7)}\`](${options.commitUrl}).

Install it as a tool:

${previewUsage(options.wheelUrl)}

Sandboxed kernels install Studio from the same URL. This release keeps the newest ${retainedPreviews} wheels from \`main\`. Pull requests from this repository also publish \`X.Y.Za<pull>.dev<run>\` wheels here, linked from a comment on each pull request, until the pull request closes. Install \`marimo-studio\` from PyPI for released versions.

Check that a wheel was built by this repository:

\`\`\`console
gh attestation verify ${options.name} -R ${options.repository}
\`\`\`
`;

const previewAssets = Effect.fnUntraced(function* () {
  const output = yield* Process.read("gh", ["release", "view", "preview", "--json", "assets"]);
  return (yield* Schema.decodeEffect(Release)(output)).assets.map(({ name }) => name);
});

/** The preview version of a release asset, when the asset is a preview wheel. */
const wheelVersion = (name: string) => previewWheel.exec(name)?.[1];

/**
 * Write `body` into the preview comment on pull request `pull`, or mark the
 * comment expired when `body` is undefined. The comment starts with `marker`,
 * so each push edits it in place.
 */
const announce = Effect.fnUntraced(function* (
  repository: string,
  pull: number,
  body: string | undefined,
) {
  const pages = yield* Schema.decodeEffect(CommentPages)(
    yield* Process.read("gh", [
      "api",
      "--paginate",
      "--slurp",
      `repos/${repository}/issues/${pull}/comments`,
    ]),
  );
  const comment = pages
    .flat()
    .find(({ user, body }) => user.login === "github-actions[bot]" && body.startsWith(marker));
  if (comment === undefined && body === undefined) {
    return;
  }
  const text = `${marker}\n\n${body ?? "The preview of this pull request has expired."}\n`;
  if (comment === undefined) {
    yield* Process.read("gh", ["pr", "comment", String(pull), "--body", text]);
  } else if (comment.body !== text) {
    yield* Process.read("gh", [
      "api",
      "--method",
      "PATCH",
      `repos/${repository}/issues/comments/${comment.id}`,
      "--raw-field",
      `body=${text}`,
      "--silent",
    ]);
  }
});

const pullRequestState = Effect.fnUntraced(function* (repository: string, pull: number) {
  return yield* Schema.decodeEffect(PullRequest)(
    yield* Process.read("gh", ["api", `repos/${repository}/pulls/${pull}`]),
  );
});

const deleteAssets = Effect.fnUntraced(function* (names: ReadonlyArray<string>) {
  for (const name of names) {
    yield* Process.read("gh", ["release", "delete-asset", "preview", name, "--yes"]);
  }
});

/**
 * Publish `wheel`, built from `commit`, to the `preview` release of
 * `repository`. A main build rewrites the release notes when it is the newest
 * main wheel, because workflows can finish out of merge order, and its
 * merged pull request's comment then points at it. A build of `pullRequest`
 * publishes only while `commit` is that pull request's head, and its comment
 * follows each push.
 */
export const publishPreview = Effect.fnUntraced(function* (
  wheel: string,
  commit: string,
  repository: string,
  server: string,
  pullRequest?: number,
) {
  const path = yield* Path.Path;
  const name = path.basename(wheel);
  const version = wheelVersion(name);
  if (version === undefined) {
    return yield* NotPreviewWheel.make({ wheel: name });
  }
  const build = pullRequestBuild(version);
  if (build?.pull !== pullRequest) {
    return yield* PreviewMismatch.make(
      pullRequest === undefined ? { wheel: name } : { wheel: name, pullRequest },
    );
  }
  if (pullRequest !== undefined) {
    // Publication waits for the release lock, so the pull request can move on
    // or close before its turn comes.
    const pull = yield* pullRequestState(repository, pullRequest);
    if (pull.state !== "open" || pull.head.sha !== commit) {
      yield* Console.log(`Pull request #${pullRequest} moved past ${commit}.`);
      return;
    }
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
    if (pullRequest !== undefined) {
      return yield* NoPreviewRelease.make({ repository });
    }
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
  // A rerun at the same head can finish after a newer run of the pull request.
  const superseded = (published ?? []).some((asset) => {
    const other = pullRequestBuild(wheelVersion(asset) ?? "");
    return build !== undefined && other?.pull === build.pull && other.run > build.run;
  });
  if (superseded) {
    yield* Console.log(`A newer preview of pull request #${pullRequest} is published.`);
    return;
  }
  if (published?.includes(name) === true) {
    yield* Console.log(`${name} is already published.`);
  } else {
    yield* Process.read("gh", ["release", "upload", "preview", wheel]);
  }

  const wheels = (yield* previewAssets()).filter((asset) => wheelVersion(asset) !== undefined);
  const mainWheels = wheels
    .filter((asset) => pullRequestBuild(wheelVersion(asset) ?? "") === undefined)
    .toSorted(newestFirst);
  const stale = build === undefined ? mainWheels.slice(retainedPreviews) : [];
  if (stale.includes(name)) {
    // A commit whose checks finished after newer previews falls outside the
    // retention window, so its wheel goes away without an announcement.
    yield* deleteAssets(stale);
    yield* Console.log(`${name} is older than the newest ${retainedPreviews} previews.`);
    return;
  }
  if (build === undefined && mainWheels[0] === name) {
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

  let pull = pullRequest;
  if (pull === undefined) {
    const pulls = yield* Schema.decodeEffect(Pulls)(
      yield* Process.read("gh", ["api", `repos/${repository}/commits/${commit}/pulls`]),
    );
    pull = pulls.find(({ merged_at, base }) => merged_at !== null && base.ref === "main")?.number;
  }
  if (pull !== undefined) {
    const tracking =
      build === undefined
        ? ""
        : "\n\nThis preview follows the pull request head and expires when the pull request closes.";
    yield* announce(
      repository,
      pull,
      `marimo-studio \`${version}\` from [\`${commit.slice(0, 7)}\`](${server}/${repository}/commit/${commit}) is available as a [preview build](${releaseUrl}):\n\n` +
        `${previewUsage(wheelUrl)}${tracking}`,
    );
  }

  // The comment advertises the new wheel before the older wheels go away.
  yield* deleteAssets([
    ...stale,
    ...wheels.filter(
      (asset) =>
        asset !== name &&
        pull !== undefined &&
        pullRequestBuild(wheelVersion(asset) ?? "")?.pull === pull,
    ),
  ]);
  yield* Console.log(`Published ${wheelUrl}`);
});

/**
 * Expire the preview of closed pull request `pullRequest`: mark its comment
 * expired and delete its wheels. A pull request merged into main keeps its
 * comment, which the main build of its merge commit takes over.
 */
export const expirePreview = Effect.fnUntraced(function* (pullRequest: number, repository: string) {
  const pull = yield* pullRequestState(repository, pullRequest);
  if (pull.state !== "closed" || (pull.merged && pull.base.ref === "main")) {
    yield* Console.log(`Pull request #${pullRequest} keeps its preview.`);
    return;
  }
  yield* announce(repository, pullRequest, undefined);
  const assets = yield* previewAssets().pipe(
    Effect.catchTag("CommandFailed", (error) =>
      error.stderr.includes("release not found") ? Effect.succeed([]) : Effect.fail(error),
    ),
  );
  yield* deleteAssets(
    assets.filter((asset) => pullRequestBuild(wheelVersion(asset) ?? "")?.pull === pullRequest),
  );
  yield* Console.log(`Expired the preview of pull request #${pullRequest}.`);
});

const pullRequestFlag = Flag.Int("pull-request").pipe(
  Flag.withDescription("The pull request whose head the build packages."),
  Flag.optional,
);

const commit = Argument.String("commit").pipe(
  Argument.withDescription("The 40-character commit SHA."),
  Argument.withSchema(Checkout.Sha),
);

export const command = Command.make("release").pipe(
  Command.withDescription("Check releases, and number and publish preview builds."),
  Command.withSubcommands([
    Command.make("require-checks", { commit }, ({ commit }) => requireChecks(commit)).pipe(
      Command.withDescription(
        "Require CI, Platform acceptance, and Documentation to pass on main.",
      ),
    ),
    Command.make(
      "preview-version",
      {
        commit,
        pullRequest: pullRequestFlag,
        run: Flag.Int("run").pipe(
          Flag.withDescription("The CI run number of a pull request build."),
          Flag.optional,
        ),
      },
      ({ commit, pullRequest, run }) =>
        Effect.gen(function* () {
          if (Option.isSome(pullRequest) !== Option.isSome(run)) {
            return yield* PartialBuild.make();
          }
          const build = Option.zipWith(pullRequest, run, (number, run) => ({ number, run }));
          const version = yield* previewVersion(commit, {
            pullRequest: Option.getOrUndefined(build),
          });
          yield* Console.log(version);
        }),
    ).pipe(
      Command.withDescription("Print the preview version of a commit or a pull request build."),
    ),
    Command.make(
      "publish-preview",
      {
        wheel: Argument.File("wheel", { mustExist: true }).pipe(
          Argument.withDescription("The preview wheel to publish."),
        ),
        commit,
        pullRequest: pullRequestFlag,
      },
      ({ wheel, commit, pullRequest }) =>
        Effect.gen(function* () {
          const repository = yield* Config.String("GH_REPO");
          const server = yield* Config.String("GITHUB_SERVER_URL").pipe(
            Config.withDefault("https://github.com"),
          );
          yield* publishPreview(
            wheel,
            commit,
            repository,
            server,
            Option.getOrUndefined(pullRequest),
          );
        }),
    ).pipe(Command.withDescription("Upload a preview wheel to the preview release of GH_REPO.")),
    Command.make(
      "expire-preview",
      {
        pullRequest: Argument.Int("pull-request").pipe(
          Argument.withDescription("The closed pull request whose preview expires."),
        ),
      },
      ({ pullRequest }) =>
        Effect.gen(function* () {
          const repository = yield* Config.String("GH_REPO");
          yield* expirePreview(pullRequest, repository);
        }),
    ).pipe(Command.withDescription("Expire the preview of a closed pull request of GH_REPO.")),
  ]),
);

if (import.meta.main) {
  Node.main(command);
}
