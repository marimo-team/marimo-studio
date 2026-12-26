import { it } from "@effect/vitest";
import { Effect, Schema } from "effect";
import { describe, expect, test } from "vite-plus/test";

import type { Phase, Report } from "../src/Readiness.ts";

import { pageState, Readiness } from "../src/Readiness.ts";

const cell = (phase: Phase) => ({ phase, failure: null, scope: "cell" as const });

describe("pageState", () => {
  test.each([
    ["closed", [], "ready"],
    ["connecting", ["connecting"], "connecting"],
    ["live", ["ready", "missing", "error"], "ready"],
    ["live", ["ready", "updating"], "loading"],
    ["live", ["loading"], "loading"],
    ["interrupted", ["ready"], "loading"],
    ["reconnecting", ["ready"], "reconnecting"],
    ["failed", ["ready"], "error"],
  ] as const)("a %s connection with hosts %j is %s", (connection, phases, state) => {
    expect(pageState([connection], phases)).toBe(state);
  });

  test.each([
    [["live", "connecting"], "loading"],
    [["live", "failed"], "ready"],
    [["failed", "connecting"], "loading"],
    [["failed", "failed"], "error"],
    [["connecting", "connecting"], "connecting"],
  ] as const)("connections %j are %s", (connections, state) => {
    expect(pageState(connections, ["ready"])).toBe(state);
  });
});

/**
 * What a page does to its readiness: a host reports a phase or goes away,
 * the page opens a connection, the connection changes, page code calls
 * `ready()`, or the microtasks run.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Report", {
    host: Schema.Literals([0, 1]),
    phase: Schema.Literals(["connecting", "loading", "updating", "ready", "missing", "error"]),
  }),
  Schema.TaggedStruct("Forget", { host: Schema.Literals([0, 1]) }),
  Schema.TaggedStruct("Connect", {}),
  Schema.TaggedStruct("Connection", {
    state: Schema.Literals([
      "closed",
      "connecting",
      "live",
      "interrupted",
      "reconnecting",
      "failed",
    ]),
  }),
  Schema.TaggedStruct("Wait", {}),
  Schema.TaggedStruct("Settle", {}),
]);
type Command = typeof Command.Type;

const settle = async () => {
  for (let turn = 0; turn < 4; turn += 1) {
    await Promise.resolve();
  }
};

/** Once the microtasks run and the page shows `ready`, every `ready()` call has resolved. */
const everyWaitResolvesOnceReady = async (commands: ReadonlyArray<Command>) => {
  const root = document.createElement("html");
  const hosts = [document.createElement("marimo-cell"), document.createElement("marimo-cell")];
  const readiness = new Readiness(root);
  let report: Report | undefined;
  const waits: Array<{ resolved: boolean }> = [];
  for (const command of commands) {
    switch (command._tag) {
      case "Report":
        readiness.report(hosts[command.host], cell(command.phase));
        break;
      case "Forget":
        readiness.forget(hosts[command.host]);
        break;
      case "Connect":
        report = readiness.connect();
        break;
      case "Connection":
        (report ??= readiness.connect())(command.state);
        break;
      case "Wait": {
        const wait = { resolved: false };
        waits.push(wait);
        void readiness.ready().then(() => (wait.resolved = true));
        break;
      }
      case "Settle":
        await settle();
        if (readiness.state === "ready" && waits.some(({ resolved }) => !resolved)) {
          return false;
        }
        break;
    }
  }
  return true;
};

describe("Readiness", () => {
  it.effect.prop(
    "resolves every ready() call once the page settles in ready",
    [Schema.Array(Command).check(Schema.isMaxLength(30))],
    ([commands]) => Effect.promise(() => everyWaitResolvesOnceReady(commands)),
    { arbitrary: { runs: 1000, size: 30 } },
  );

  test("follows the connection the page opened last", async () => {
    const root = document.createElement("html");
    const readiness = new Readiness(root);
    const closing = readiness.connect();
    const opening = readiness.connect();
    opening("live");
    closing("closed");
    await Promise.resolve();

    expect(root.getAttribute("data-marimo-studio-state")).toBe("ready");
  });

  test("writes the page state and fires its events as the presentation settles", async () => {
    const root = document.createElement("html");
    const host = document.createElement("marimo-cell");
    const events: Array<string> = [];
    for (const type of ["marimo-studio:runtime-ready", "marimo-studio:idle"]) {
      document.addEventListener(type, () => events.push(type));
    }
    const readiness = new Readiness(root);
    readiness.report(host, cell("connecting"));
    const report = readiness.connect();
    await Promise.resolve();
    expect(root.getAttribute("data-marimo-studio-state")).toBe("connecting");

    report("live");
    readiness.report(host, cell("ready"));
    await readiness.ready();

    expect(root.getAttribute("data-marimo-studio-state")).toBe("ready");
    expect(events).toEqual(["marimo-studio:runtime-ready", "marimo-studio:idle"]);
  });

  test("reports connecting until the first host mounts", async () => {
    const root = document.createElement("html");
    const host = document.createElement("marimo-output");
    const readiness = new Readiness(root);
    await Promise.resolve();
    expect(root.getAttribute("data-marimo-studio-state")).toBe("connecting");

    readiness.report(host, { phase: "loading", failure: null, scope: "output" });
    await Promise.resolve();
    expect(root.getAttribute("data-marimo-studio-state")).toBe("loading");
    readiness.report(host, { phase: "ready", failure: null, scope: "output" });
    await readiness.ready();
    expect(root.getAttribute("data-marimo-studio-state")).toBe("ready");
  });

  test("hears the page become ready again only after it left ready", async () => {
    const root = document.createElement("html");
    const host = document.createElement("marimo-cell");
    const readiness = new Readiness(root);
    readiness.connect()("live");
    readiness.report(host, cell("ready"));
    await readiness.ready();
    let entered = false;
    const next = readiness.entered().then(() => (entered = true));

    readiness.report(host, cell("ready"));
    await Promise.resolve();
    await Promise.resolve();
    expect(entered).toBe(false);

    readiness.report(host, cell("updating"));
    await Promise.resolve();
    expect(root.getAttribute("data-marimo-studio-state")).toBe("loading");
    readiness.report(host, cell("ready"));
    await next;
    expect(root.getAttribute("data-marimo-studio-state")).toBe("ready");
  });

  test("lists the connection's and the hosts' problems", () => {
    const readiness = new Readiness(document.createElement("html"));
    readiness.connect()("failed", {
      code: "unauthorized",
      message: "Unauthorized",
      severity: "error",
      scope: "runtime",
    });
    readiness.report(document.createElement("marimo-cell"), {
      phase: "error",
      failure: { code: "cell-name-missing", message: "Choose a cell name." },
      scope: "cell",
      target: "summary",
    });

    expect(readiness.diagnostics().map((diagnostic) => diagnostic.code)).toEqual([
      "unauthorized",
      "cell-name-missing",
    ]);
  });

  test("lists a host without a result once its notebook has run a cell", () => {
    const readiness = new Readiness(document.createElement("html"));
    const host = document.createElement("div");
    const missing = { phase: "missing", failure: null, scope: "cell", target: "summary" } as const;

    readiness.report(host, { ...missing, ran: false });
    expect(readiness.diagnostics()).toEqual([]);

    readiness.report(host, { ...missing, ran: true });
    expect(readiness.diagnostics().map(({ code }) => code)).toEqual(["cell-missing"]);
  });

  test("lists each distinct error a page script raised, and tells followers", async () => {
    const readiness = new Readiness(document.createElement("html"));
    const seen: Array<ReadonlyArray<string>> = [];
    readiness.follow((diagnostics) => seen.push(diagnostics.map(({ message }) => message)));
    const raised = {
      code: "page-script-error",
      message: "TypeError: document.body.missingFunction is not a function",
      severity: "error",
      scope: "page",
      location: { url: "http://127.0.0.1:1/brief/", line: 84, column: 21 },
    } as const;

    readiness.pageError(raised);
    readiness.pageError(raised);
    await settle();

    expect(readiness.diagnostics()).toEqual([raised]);
    expect(seen).toEqual([[], [raised.message]]);
  });

  test("a source settles its recorded update even when another source has failed", async () => {
    const root = document.createElement("html");
    const readiness = new Readiness(root);
    const host = document.createElement("marimo-cell");
    const theory = readiness.connect("theory");
    const lab = readiness.connect("lab");

    theory("live");
    readiness.report(host, { ...cell("ready"), source: "theory" });
    await settle();
    expect(readiness.state).toBe("loading");

    lab("failed", {
      code: "not-found",
      message: "Missing recording",
      severity: "error",
      scope: "runtime",
    });
    const switched = readiness.entered("theory");
    theory("reconnecting");
    readiness.report(host, { ...cell("updating"), source: "theory" });
    await settle();
    theory("live");
    readiness.report(host, { ...cell("ready"), source: "theory" });
    await switched;

    expect(readiness.state).toBe("ready");
    expect(readiness.diagnostics()).toMatchObject([
      { scope: "runtime", source: "lab", code: "not-found" },
    ]);
  });

  test("a switch of one notebook waits for renders, unless another notebook keeps one", async () => {
    const readiness = new Readiness(document.createElement("html"));
    const render = document.createElement("marimo-output");
    const rendering = (phase: Phase) =>
      readiness.report(render, { phase, failure: null, scope: "output" });
    readiness.connect(null)("live");
    const lab = readiness.connect("lab");
    lab("live");
    rendering("ready");
    await settle();

    let switched = false;
    void readiness.entered(null).then(() => (switched = true));
    rendering("updating");
    await settle();
    expect(switched).toBe(false);
    rendering("ready");
    await settle();
    expect(switched).toBe(true);

    const host = document.createElement("marimo-cell");
    lab("reconnecting");
    rendering("updating");
    const next = readiness.entered(null);
    readiness.report(host, { ...cell("updating"), source: null });
    await settle();
    readiness.report(host, { ...cell("ready"), source: null });
    await next;
    expect(readiness.state).toBe("reconnecting");
  });
});
