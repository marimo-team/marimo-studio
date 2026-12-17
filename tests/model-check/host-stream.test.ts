import { readFile } from "node:fs/promises";
import { check } from "tla";
import { describe, expect, test } from "vite-plus/test";

const [source, config] = await Promise.all([
  readFile(new URL("HostStream.tla", import.meta.url), "utf8"),
  readFile(new URL("HostStream.cfg", import.meta.url), "utf8"),
]);

const withConstants = (overrides: Readonly<Record<string, string>>): string => {
  let next = config;
  for (const [name, value] of Object.entries(overrides)) {
    const pattern = new RegExp(`^(\\s*${name}\\s*=\\s*).*$`, "m");
    if (!pattern.test(next)) {
      throw new Error(`HostStream.cfg declares no constant ${name}.`);
    }
    next = next.replace(pattern, `$1${value}`);
  }
  return next;
};

/** Check that the model reaches `scenario`, and return the path to it. */
const reach = async (scenario: string) => {
  const result = await check({
    source: source.replace(/^=+\s*$/m, `Witness == ~(${scenario})\n$&`),
    config: `${config}\nINVARIANT Witness\n`,
  });
  expect(result).toMatchObject({ violation: { name: "Witness" } });
  return result.violation?.trace ?? [];
};

describe("a page following the host's notebook stream", () => {
  test("keeps its records and widget state true to the host", async () => {
    const result = await check({ source, config });

    expect(result).toMatchObject({ status: "success", queuedStates: 0 });
  });

  // Each scenario is a state the page reaches. The checker reports its
  // negation as violated, with the path that reaches it.
  test("catches up with a replacement reader after rediscovery", async () => {
    const trace = await reach(String.raw`replaced /\ ready /\ synced # 0 /\ inbox = <<>>`);
    expect(trace.map((step) => step.action)).toEqual(
      expect.arrayContaining(["Replace", "Rediscover", "Answer"]),
    );
  });

  test("reads the widget state of the runtime it follows", async () => {
    const trace = await reach(String.raw`ready /\ synced # 0`);

    expect(trace.map((step) => step.action)).toContain("Answer");
  });

  test("rebuilds from a snapshot when the host forgot its cursor", async () => {
    const trace = await reach(
      String.raw`ready /\ inbox = <<>> /\ synced # 0 /\ kept > 1 /\ drops > 0 /\ cursor >= kept`,
    );

    expect(trace.map((step) => step.action)).toEqual(
      expect.arrayContaining(["Expire", "Drop", "Connect"]),
    );
  });

  test("forgets a runtime the host stopped while the page was away", async () => {
    const trace = await reach(
      String.raw`ready /\ inbox = <<>> /\ started = 1 /\ host = 0 /\ drops > 0 /\ synced = 0`,
    );

    expect(trace.at(-1)?.state.records).toBe(0);
  });
});

describe("a page that forgets too little", () => {
  test("forgetting only at reset keeps the state of a runtime a snapshot without a cursor no longer lists", async () => {
    const result = await check({ source, config: withConstants({ Widgets: '"reset"' }) });

    expect(result.violation?.name).toBe("SyncedNamesListedRuntime");
    const trace = result.violation?.trace ?? [];
    const actions = trace.map((step) => step.action);
    // The read answers after a connection without a cursor started the records over.
    expect(actions.lastIndexOf("Connect")).toBeLessThan(actions.lastIndexOf("Answer"));
    expect(trace.findLast((step) => step.action === "Connect")?.state.cursor).toBe(0);
    expect(trace.at(-1)?.state.records).toBe(0);
  });

  test("forgetting only at runtime.removed keeps the state of a runtime a reset's snapshot no longer lists", async () => {
    const result = await check({
      source,
      config: withConstants({ Widgets: '"removed"', Replacements: "FALSE" }),
    });

    expect(result.violation?.name).toBe("SyncedNamesListedRuntime");
    const trace = result.violation?.trace ?? [];
    expect(trace.map((step) => step.action)).toEqual(
      expect.arrayContaining(["Answer", "Stop", "Expire", "Connect"]),
    );
    expect(trace.at(-1)?.state.records).toBe(0);
  });
});

describe("a host that replays past a forgotten cursor", () => {
  test("leaves a caught-up page without the events it missed", async () => {
    const result = await check({ source, config: withConstants({ Resets: "FALSE" }) });

    expect(result.violation?.name).toBe("CaughtUpRecordsMatchHost");
    const trace = result.violation?.trace ?? [];
    const actions = trace.map((step) => step.action);
    expect(actions.indexOf("Expire")).toBeLessThan(actions.lastIndexOf("Connect"));
    expect(trace.at(-1)?.state.records).not.toBe(trace.at(-1)?.state.host);
  });
});
