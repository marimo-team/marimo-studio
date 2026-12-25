// Choose how much of a workflow to run: `full`, `changed` (the contracts the
// changed paths select), or `reuse` (a main push whose exact Git tree already
// passed on its pull request). A pull request records its tested tree as an
// artifact named after the tree, which the main push looks up.
//
// The pr-validation action runs this before the workspace installs
// dependencies, so it imports Node built-ins only.
import { execFileSync } from "node:child_process";
import { appendFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

type Mode = "full" | "changed" | "reuse";

interface WorkflowRun {
  readonly id: number;
  readonly status: string;
  readonly conclusion: string | null;
  readonly created_at: string;
  readonly run_attempt: number;
  readonly head_branch: string;
  readonly head_repository: { readonly full_name: string } | null;
  readonly html_url: string;
}

interface PullRequest {
  readonly number: number;
  readonly merged_at: string | null;
  readonly merge_commit_sha: string | null;
  readonly base: { readonly ref: string };
  readonly head: {
    readonly label: string;
    readonly ref: string;
    readonly sha: string;
    readonly repo: { readonly full_name: string } | null;
  };
}

interface Artifact {
  readonly name: string;
  readonly expired: boolean;
}

const environment = process.env;
const required = (name: string): string => {
  const value = environment[name];
  if (!value) {
    throw new Error(`${name} is required`);
  }
  return value;
};
const event = required("GITHUB_EVENT_NAME");
const repository = required("GITHUB_REPOSITORY");
const workflow = required("VALIDATION_WORKFLOW");
const api = environment.GITHUB_API_URL ?? "https://api.github.com";
const objectId = /^([0-9a-f]{40}|[0-9a-f]{64})$/;
const artifactPrefix = "pr-validation-tree-";

const record = (mode: Mode, explanation: string, tree?: string): void => {
  const outputs = [`mode=${mode}`];
  if (tree !== undefined) {
    // upload-artifact needs a file, so the tree is written to one as well.
    const file = join(required("RUNNER_TEMP"), "pr-validation-tree");
    writeFileSync(file, `${tree}\n`);
    outputs.push(`tree=${tree}`, `tree-file=${file}`);
  }
  appendFileSync(required("GITHUB_OUTPUT"), `${outputs.join("\n")}\n`);
  appendFileSync(
    required("GITHUB_STEP_SUMMARY"),
    `### Pull request validation\n\n${explanation}\n`,
  );
};

const github = async <T>(path: string, query: Readonly<Record<string, string>> = {}) => {
  const url = new URL(`${api}/repos/${repository}/${path}`);
  for (const [key, value] of Object.entries(query)) {
    url.searchParams.set(key, value);
  }
  const response = await fetch(url, {
    headers: {
      accept: "application/vnd.github+json",
      authorization: `Bearer ${required("GH_TOKEN")}`,
      "x-github-api-version": "2022-11-28",
    },
  });
  if (!response.ok) {
    throw new Error(`${url.pathname} answered ${response.status}`);
  }
  // SAFETY: the GitHub REST API documents the shape of each route read here.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  return (await response.json()) as T;
};
const attempt = async <T>(read: () => Promise<T>): Promise<T | undefined> => {
  try {
    return await read();
  } catch {
    return undefined;
  }
};

const latestRun = (runs: ReadonlyArray<WorkflowRun>, branch: string, owner: string) =>
  runs
    .filter((run) => run.head_branch === branch && run.head_repository?.full_name === owner)
    .toSorted(
      (left, right) =>
        right.created_at.localeCompare(left.created_at) || right.run_attempt - left.run_attempt,
    )
    .at(0);
const passed = (run: WorkflowRun | undefined) =>
  run?.status === "completed" && run.conclusion === "success";
const treeOf = (revision: string) =>
  execFileSync("git", ["rev-parse", `${revision}^{tree}`], { encoding: "utf8" }).trim();

const resolve = async (): Promise<readonly [Mode, string, string?]> => {
  const reuse = environment.VALIDATION_REUSE !== "false";
  // The tested tree is recorded whatever the comparison base says.
  const tested = event === "pull_request" && reuse ? treeOf("HEAD") : undefined;
  if (tested !== undefined && !objectId.test(tested)) {
    throw new Error("The checked-out Git tree is invalid.");
  }
  if (event !== "push" && event !== "pull_request") {
    return ["full", "This event requires complete validation."];
  }

  const branch = environment.GITHUB_BASE_REF || required("GITHUB_REF_NAME");
  const base = environment.VALIDATION_BASE_SHA ?? "";
  if (!objectId.test(base)) {
    return ["full", "The comparison base is unavailable. Complete validation is required.", tested];
  }
  // A stacked pull request compares against the head of the one below it, which
  // that pull request's own run validates.
  const stacked = event === "pull_request" && branch !== "main";
  const baseRuns = await attempt(() =>
    github<{ workflow_runs: Array<WorkflowRun> }>(`actions/workflows/${workflow}/runs`, {
      branch,
      event: stacked ? "pull_request" : "push",
      head_sha: base,
      per_page: "10",
    }),
  );
  if (baseRuns === undefined) {
    return ["full", "Base validation could not be read. Complete validation is required.", tested];
  }
  // Pushing a stack can start a branch's run twice and cancel one of the two.
  const baseRun = latestRun(
    baseRuns.workflow_runs.filter((run) => !stacked || run.conclusion !== "cancelled"),
    branch,
    repository,
  );
  if (
    baseRun !== undefined &&
    baseRun.status !== "completed" &&
    (stacked || environment.VALIDATION_PENDING === "changed")
  ) {
    return [
      "changed",
      `The comparison base is still running ${workflow}. Validate the changed files.`,
      tested,
    ];
  }
  if (!passed(baseRun)) {
    return [
      "full",
      `The comparison base has no successful ${workflow} run. Complete validation is required.`,
      tested,
    ];
  }
  if (event === "pull_request" || environment.GITHUB_REF !== "refs/heads/main" || !reuse) {
    return ["changed", "The comparison base passed. Validate the changed files.", tested];
  }

  const commit = required("GITHUB_SHA");
  const fallback = (reason: string): readonly [Mode, string] => [
    "changed",
    `${reason} The main workflow will run.`,
  ];
  const pulls = await attempt(() => github<Array<PullRequest>>(`commits/${commit}/pulls`));
  if (pulls === undefined) {
    return fallback("The associated pull request could not be resolved.");
  }
  const merged = pulls.filter(
    (pull) =>
      pull.merged_at !== null && pull.merge_commit_sha === commit && pull.base.ref === branch,
  );
  const [pull] = merged;
  if (merged.length !== 1 || pull === undefined) {
    return fallback("The main commit has no unique merged pull request.");
  }
  const { number, head } = pull;
  const owner = head.repo?.full_name;
  if (owner !== repository) {
    return fallback(`Pull request #${number} comes from another repository.`);
  }
  const headPulls = await attempt(() =>
    github<Array<PullRequest>>("pulls", { state: "all", head: head.label, per_page: "100" }),
  );
  if (headPulls === undefined) {
    return fallback(`Pull request #${number} head ownership could not be read.`);
  }
  const owners = headPulls.filter((candidate) => candidate.head.sha === head.sha);
  if (owners.length !== 1 || owners[0]?.number !== number) {
    return fallback(`Pull request #${number} does not uniquely own its head commit.`);
  }
  const mergedTree = await attempt(async () => treeOf(commit));
  if (mergedTree === undefined || !objectId.test(mergedTree)) {
    return fallback("The merged Git tree could not be read.");
  }
  const runs = await attempt(() =>
    github<{ workflow_runs: Array<WorkflowRun> }>(`actions/workflows/${workflow}/runs`, {
      event: "pull_request",
      head_sha: head.sha,
      per_page: "10",
    }),
  );
  if (runs === undefined) {
    return fallback(`Pull request #${number} workflow evidence could not be read.`);
  }
  const run = latestRun(runs.workflow_runs, head.ref, owner);
  if (run === undefined || !passed(run)) {
    return fallback(`Pull request #${number} has no successful ${workflow} run.`);
  }
  const artifacts = await attempt(() =>
    github<{ artifacts: Array<Artifact> }>(`actions/runs/${run.id}/artifacts`, {
      name: `${artifactPrefix}${mergedTree}`,
    }),
  );
  if (artifacts === undefined) {
    return fallback(`Pull request #${number} tested-tree evidence could not be read.`);
  }
  if (
    !artifacts.artifacts.some(
      ({ name, expired }) => name === `${artifactPrefix}${mergedTree}` && !expired,
    )
  ) {
    return fallback(`Pull request #${number} tested a different Git tree.`);
  }
  return [
    "reuse",
    `Pull request #${number} passed ${workflow} for Git tree \`${mergedTree}\`: ${run.html_url}`,
  ];
};

const [mode, explanation, tree] = await resolve();
record(mode, explanation, tree);
