import type { AddressInfo } from "node:net";

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { chmod, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { delimiter, join } from "node:path";
import { onTestFinished, test } from "vite-plus/test";

interface PullRequest {
  readonly number: number;
  readonly merged_at: string;
  readonly merge_commit_sha: string;
  readonly base: { readonly ref: string };
  readonly head: {
    readonly label: string;
    readonly ref: string;
    readonly sha: string;
    readonly repo: { readonly full_name: string };
  };
}

interface WorkflowRun {
  readonly id: number;
  readonly status: string;
  readonly conclusion: string | null;
  readonly created_at: string;
  readonly run_attempt: number;
  readonly head_branch: string;
  readonly head_repository: { readonly full_name: string };
  readonly html_url: string;
}

/** What the fake GitHub API answers. A missing route answers 500. */
interface GitHub {
  readonly pulls?: ReadonlyArray<PullRequest>;
  readonly headPulls?: ReadonlyArray<PullRequest>;
  readonly baseRuns?: ReadonlyArray<WorkflowRun>;
  readonly runs?: ReadonlyArray<WorkflowRun>;
  readonly artifacts?: ReadonlyArray<string>;
}

const resolver = join(import.meta.dirname, "resolve.ts");
const repository = "marimo-team/marimo-studio";
const mergedTree = "a".repeat(40);
const headSha = "b".repeat(40);

const pull = (overrides: Partial<PullRequest> = {}): PullRequest => ({
  number: 7,
  merged_at: "2026-09-05T00:00:00Z",
  merge_commit_sha: "c".repeat(40),
  base: { ref: "main" },
  head: {
    label: "marimo-team:topic",
    ref: "topic",
    sha: headSha,
    repo: { full_name: repository },
  },
  ...overrides,
});

const workflowRun = (overrides: Partial<WorkflowRun> = {}): WorkflowRun => ({
  id: 91,
  status: "completed",
  conclusion: "success",
  created_at: "2026-09-05T00:00:00Z",
  run_attempt: 1,
  head_branch: "topic",
  head_repository: { full_name: repository },
  html_url: "https://example.test/run/91",
  ...overrides,
});

const merged: GitHub = {
  pulls: [pull()],
  headPulls: [pull()],
  baseRuns: [workflowRun({ head_branch: "main" })],
  runs: [workflowRun()],
  artifacts: [`pr-validation-tree-${mergedTree}`],
};

type Body =
  | ReadonlyArray<PullRequest>
  | { readonly workflow_runs: ReadonlyArray<WorkflowRun> }
  | { readonly artifacts: ReadonlyArray<{ readonly name: string; readonly expired: boolean }> };

/** The body the fake GitHub API answers for `url`, or `undefined` for a 500. */
const answer = (github: GitHub, url: URL): Body | undefined => {
  const route = url.pathname.replace(`/repos/${repository}/`, "");
  if (route.startsWith("commits/") && route.endsWith("/pulls")) {
    return github.pulls;
  }
  if (route === "pulls") {
    return github.headPulls;
  }
  if (route.startsWith("actions/workflows/")) {
    const runs = url.searchParams.get("event") === "push" ? github.baseRuns : github.runs;
    return runs && { workflow_runs: runs };
  }
  if (route.endsWith("/artifacts")) {
    return (
      github.artifacts && {
        artifacts: github.artifacts
          .filter((name) => name === url.searchParams.get("name"))
          .map((name) => ({ name, expired: false })),
      }
    );
  }
  return undefined;
};

/** Serve `github` on a port the operating system picks. */
const serve = async (github: GitHub) => {
  const server = createServer((request, response) => {
    const body = answer(github, new URL(request.url ?? "/", "http://localhost"));
    response.writeHead(body === undefined ? 500 : 200, { "content-type": "application/json" });
    response.end(JSON.stringify(body ?? {}));
  });
  await new Promise<void>((listening) => {
    server.listen(0, "127.0.0.1", listening);
  });
  onTestFinished(
    () =>
      new Promise<void>((closed) => {
        server.close(() => closed());
      }),
  );
  // SAFETY: a server listening on a TCP host and port reports an AddressInfo.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
};

/** The step outputs and summary that one resolver run records. */
interface Resolved {
  readonly mode: string | undefined;
  readonly tree: string | undefined;
  readonly treeFile: string | undefined;
  readonly explanation: string;
}

const resolve = async (github: GitHub, environment: NodeJS.ProcessEnv = {}): Promise<Resolved> => {
  const directory = await mkdtemp(join(tmpdir(), "pr-validation-test-"));
  onTestFinished(() => rm(directory, { force: true, recursive: true }));
  // `git rev-parse <revision>^{tree}` answers the tree of the checkout.
  await writeFile(join(directory, "git"), '#!/bin/sh\necho "$GIT_TREE"\n');
  await chmod(join(directory, "git"), 0o755);
  const output = join(directory, "output");
  const summary = join(directory, "summary");
  await writeFile(output, "");
  await writeFile(summary, "");
  const api = await serve(github);
  const status = await new Promise<number | null>((exited) => {
    spawn(process.execPath, [resolver], {
      stdio: "inherit",
      env: {
        ...process.env,
        PATH: `${directory}${delimiter}${process.env.PATH}`,
        GIT_TREE: mergedTree,
        GH_TOKEN: "token",
        // A pull request run sets GITHUB_BASE_REF to its base branch, which a
        // push leaves unset. Cases that need a base ref set it themselves.
        GITHUB_BASE_REF: "",
        GITHUB_EVENT_NAME: "push",
        GITHUB_OUTPUT: output,
        GITHUB_REF: "refs/heads/main",
        GITHUB_REF_NAME: "main",
        GITHUB_REPOSITORY: repository,
        GITHUB_SHA: pull().merge_commit_sha,
        GITHUB_STEP_SUMMARY: summary,
        RUNNER_TEMP: directory,
        VALIDATION_BASE_SHA: "e".repeat(40),
        VALIDATION_WORKFLOW: "platforms.yml",
        GITHUB_API_URL: api,
        ...environment,
      },
    }).on("exit", exited);
  });
  assert.equal(status, 0);
  const outputs = new Map(
    (await readFile(output, "utf8"))
      .trim()
      .split("\n")
      .map((line) => {
        const separator = line.indexOf("=");
        return [line.slice(0, separator), line.slice(separator + 1)] as const;
      }),
  );
  return {
    mode: outputs.get("mode"),
    tree: outputs.get("tree"),
    treeFile: outputs.get("tree-file"),
    explanation: await readFile(summary, "utf8"),
  };
};

const pullRequest = { GITHUB_EVENT_NAME: "pull_request", GITHUB_BASE_REF: "main" };

test("a main push reuses the run whose tested tree matches the merged tree", async () => {
  const result = await resolve(merged);
  assert.equal(result.mode, "reuse");
  assert.match(result.explanation, /passed platforms\.yml for Git tree/);
});

test("a pull request validates its changed files and records its tested tree", async () => {
  const result = await resolve(merged, pullRequest);
  assert.equal(result.mode, "changed");
  assert.equal(result.tree, mergedTree);
  assert.equal((await readFile(result.treeFile ?? "", "utf8")).trim(), mergedTree);
  assert.match(result.explanation, /comparison base passed/);
});

test("a main push whose pull request tested another tree validates its changed files", async () => {
  const result = await resolve({ ...merged, artifacts: [`pr-validation-tree-${"d".repeat(40)}`] });
  assert.equal(result.mode, "changed");
  assert.match(result.explanation, /tested a different Git tree/);
});

test("a failed pull request run validates the changed files after merge", async () => {
  const result = await resolve({ ...merged, runs: [workflowRun({ conclusion: "failure" })] });
  assert.equal(result.mode, "changed");
  assert.match(result.explanation, /no successful platforms\.yml run/);
});

test("a failed base run requires complete validation", async () => {
  const failed = [workflowRun({ head_branch: "main", conclusion: "failure" })];
  const result = await resolve({ ...merged, baseRuns: failed });
  assert.equal(result.mode, "full");
  assert.match(result.explanation, /comparison base has no successful platforms\.yml run/);
});

test("an unreadable base requires complete validation", async () => {
  const result = await resolve({ ...merged, baseRuns: undefined }, pullRequest);
  assert.equal(result.mode, "full");
  assert.equal(result.tree, mergedTree);
});

test("workflows that publish artifacts validate changes after a successful base", async () => {
  const result = await resolve(merged, { VALIDATION_REUSE: "false" });
  assert.equal(result.mode, "changed");
});

test("a head commit that several pull requests share validates after merge", async () => {
  const result = await resolve({ ...merged, headPulls: [pull(), pull({ number: 8 })] });
  assert.equal(result.mode, "changed");
  assert.match(result.explanation, /does not uniquely own its head commit/);
});

test("a fork pull request validates after merge", async () => {
  const fork = pull({
    head: {
      label: "contributor:topic",
      ref: "topic",
      sha: headSha,
      repo: { full_name: "contributor/marimo-studio" },
    },
  });
  const result = await resolve({ ...merged, pulls: [fork] });
  assert.equal(result.mode, "changed");
  assert.match(result.explanation, /comes from another repository/);
});

test("unreadable pull request evidence validates after merge", async () => {
  const result = await resolve({ ...merged, runs: undefined });
  assert.equal(result.mode, "changed");
  assert.match(result.explanation, /workflow evidence could not be read/);
});

test("a running base validates changed files only when the workflow allows it", async () => {
  const running = [workflowRun({ head_branch: "main", status: "in_progress", conclusion: null })];
  const pending = await resolve(
    { ...merged, baseRuns: running },
    { ...pullRequest, VALIDATION_PENDING: "changed" },
  );
  assert.equal(pending.mode, "changed");
  assert.match(pending.explanation, /still running platforms\.yml/);

  const strict = await resolve({ ...merged, baseRuns: running }, pullRequest);
  assert.equal(strict.mode, "full");
});

const stacked = { GITHUB_EVENT_NAME: "pull_request", GITHUB_BASE_REF: "below" };
const below = (overrides: Partial<WorkflowRun> = {}) =>
  workflowRun({ head_branch: "below", ...overrides });

test("a stacked pull request validates its changed files once the one below runs", async () => {
  const running = below({ status: "in_progress", conclusion: null });
  for (const runs of [[below()], [running]]) {
    const result = await resolve({ runs }, stacked);
    assert.equal(result.mode, "changed");
    assert.equal(result.tree, mergedTree);
  }
});

test("a stacked pull request ignores a cancelled duplicate of the run below", async () => {
  const cancelled = below({ conclusion: "cancelled", created_at: "2026-09-05T00:00:01Z" });
  assert.equal((await resolve({ runs: [below(), cancelled] }, stacked)).mode, "changed");
  assert.equal((await resolve({ runs: [cancelled] }, stacked)).mode, "full");
});

test("a stacked pull request requires complete validation without a sound run below", async () => {
  for (const runs of [[], [below({ conclusion: "failure" })], [workflowRun()]]) {
    assert.equal((await resolve({ runs }, stacked)).mode, "full");
  }
});

test("a failed base requires complete validation even when pending bases are allowed", async () => {
  const failed = [workflowRun({ head_branch: "main", conclusion: "failure" })];
  const result = await resolve(
    { ...merged, baseRuns: failed },
    { ...pullRequest, VALIDATION_PENDING: "changed" },
  );
  assert.equal(result.mode, "full");
});
