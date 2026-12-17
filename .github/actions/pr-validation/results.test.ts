import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "vite-plus/test";
import { parse } from "yaml";

import { requiredWorkflows } from "../../../scripts/release.ts";

interface Step {
  readonly name?: string;
  readonly run?: string;
  readonly shell?: string;
  readonly uses?: string;
  readonly with?: Readonly<Record<string, string>>;
}

interface Job {
  readonly needs?: string | ReadonlyArray<string>;
  readonly steps?: ReadonlyArray<Step>;
}

interface Workflow {
  readonly name: string;
  readonly on: { readonly workflow_run?: { readonly workflows: ReadonlyArray<string> } };
  readonly jobs: Readonly<Record<string, Job>>;
}

const workflow = async (file: string): Promise<Workflow> => {
  const source = await readFile(new URL(`../../workflows/${file}`, import.meta.url), "utf8");
  // SAFETY: the tests read this repository's workflows, which actionlint checks.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  return parse(source) as Workflow;
};
const steps = (job: Job | undefined): ReadonlyArray<Step> => job?.steps ?? [];
const artifactStep = (job: Job | undefined, action: string, name: string): Step | undefined =>
  steps(job).find((step) => step.uses?.startsWith(`${action}@`) && step.with?.name === name);

test("platform consumers install the one package candidate the workflow builds", async () => {
  const platforms = await workflow("platforms.yml");
  const builds = Object.entries(platforms.jobs).filter(([, job]) =>
    steps(job).some((step) => step.run?.includes("node scripts/package.ts build")),
  );
  assert.deepEqual(
    builds.map(([name]) => name),
    ["artifacts"],
  );
  const download = artifactStep(
    platforms.jobs["installed-package"],
    "actions/download-artifact",
    "package-candidate",
  );
  assert.ok(download, "installed-package installs the package candidate");
  assert.ok(platforms.jobs["installed-package"]?.needs?.includes("artifacts"));
});

test("preview publication waits for every workflow the release checks require", async () => {
  const publish = await workflow("preview.yml");
  const triggers = publish.on.workflow_run?.workflows ?? [];
  const names = await Promise.all(
    requiredWorkflows.map(async ({ file }) => (await workflow(file)).name),
  );
  assert.deepEqual(triggers.toSorted(), names.toSorted());
});
