/**
 * The page readiness of `Readiness`, driven through the calls hosts, the
 * connections, and page code make, two at a time in one tick. A connection
 * the page opened after another one takes over its reports, and a connection
 * that reported `closed` reports nothing more.
 *
 * Run with `pnpm --filter @marimo-studio/presentation test:tear`.
 */
import type { Choice } from "@anomaly/tear/mbt";

import { assert, choice, expect, host, test } from "@anomaly/tear/mbt";
import { JSDOM } from "jsdom";

import type { ConnectionState, Phase, Report } from "../src/Readiness.ts";

import { Readiness } from "../src/Readiness.ts";

type Act =
  | { readonly op: "report"; readonly host: number; readonly phase: Phase }
  | { readonly op: "forget"; readonly host: number }
  | { readonly op: "connect" }
  | {
      readonly op: "connection";
      readonly state: ConnectionState;
      /** The connection the page opened last, or the one before it. */
      readonly from: "current" | "previous";
    }
  | { readonly op: "ready" }
  | { readonly op: "entered" };

interface Waiter {
  /** How many times the page had entered `ready` when the waiter was made. */
  readonly idleBefore: number;
  resolved: boolean;
  /** The page state when the promise resolved. */
  resolvedIn: string | undefined;
}

class Page {
  readonly window = new JSDOM().window;
  readonly root = this.window.document.documentElement;
  readonly readiness = new Readiness(this.root);
  readonly hosts = [
    this.window.document.createElement("marimo-cell"),
    this.window.document.createElement("marimo-cell"),
  ];
  /** The reports of each connection the page opened, oldest first. */
  readonly connections: Array<Report> = [];
  readonly waits: Array<Waiter> = [];
  readonly enters: Array<Waiter> = [];
  idle = 0;

  constructor() {
    this.window.document.addEventListener("marimo-studio:idle", () => {
      this.idle += 1;
    });
  }

  waiter(list: Array<Waiter>, promise: Promise<void>): void {
    const waiter: Waiter = { idleBefore: this.idle, resolved: false, resolvedIn: undefined };
    list.push(waiter);
    void promise.then(() => {
      waiter.resolved = true;
      waiter.resolvedIn = this.readiness.state;
    });
  }
}

interface Snap {
  readonly state: string | null;
  readonly attribute: string | null;
  readonly idle: number;
  readonly waits: ReadonlyArray<Waiter>;
  readonly enters: ReadonlyArray<Waiter>;
}

const page = host<Page, Act, null, Snap>({
  open: () => {
    const app = new Page();
    // `Readiness` makes its events with the global `CustomEvent`, which a
    // jsdom document dispatches only when it is the document's own.
    globalThis.CustomEvent = app.window.CustomEvent;
    return app;
  },
  act(app, action) {
    switch (action.op) {
      case "report":
        app.readiness.report(app.hosts[action.host], {
          phase: action.phase,
          failure: null,
          scope: "cell",
        });
        break;
      case "forget":
        app.readiness.forget(app.hosts[action.host]);
        break;
      case "connect":
        app.connections.push(app.readiness.connect());
        break;
      case "connection":
        app.connections.at(action.from === "current" ? -1 : -2)?.(action.state);
        break;
      case "ready":
        app.waiter(app.waits, app.readiness.ready());
        break;
      case "entered":
        app.waiter(app.enters, app.readiness.entered());
        break;
    }
    return null;
  },
  observe: (app) => ({
    state: app.readiness.state ?? null,
    attribute: app.root.getAttribute("data-marimo-studio-state"),
    idle: app.idle,
    waits: app.waits.map((waiter) => ({ ...waiter })),
    enters: app.enters.map((waiter) => ({ ...waiter })),
  }),
});

/** The inputs the page follows: each host's last reported phase, and the current connection. */
interface State {
  connection: ConnectionState | null;
  opened: number;
  /** Whether the current connection reported `closed`, its last report. */
  ended: boolean;
  phases: Array<Phase | null>;
}

const phases: ReadonlyArray<Phase> = [
  "connecting",
  "loading",
  "updating",
  "ready",
  "missing",
  "error",
];
const connections: ReadonlyArray<ConnectionState> = [
  "closed",
  "connecting",
  "live",
  "interrupted",
  "reconnecting",
  "failed",
];
const settled: ReadonlySet<Phase | null> = new Set(["ready", "missing", "error", null]);

export default test<Act, State, { page: typeof page }>({
  id: "presentation-readiness",
  maxSteps: 12,
  concurrency: 2,
  hosts: { page },
  state: () => ({ connection: null, opened: 0, ended: false, phases: [null, null] }),
  choices(): Array<Choice<Act>> {
    return [
      ...[0, 1].flatMap((index) =>
        phases.map((phase) => choice<Act>({ op: "report", host: index, phase })),
      ),
      choice<Act>({ op: "forget", host: 0 }),
      choice<Act>({ op: "forget", host: 1 }),
      choice<Act>({ op: "connect" }),
      ...connections.flatMap((state) => [
        choice<Act>({ op: "connection", state, from: "current" }),
        choice<Act>({ op: "connection", state, from: "previous" }),
      ]),
      choice<Act>({ op: "ready" }, 3),
      choice<Act>({ op: "entered" }, 3),
    ];
  },
  act(w, action) {
    if (action.op === "report") {
      w.state.phases[action.host] = action.phase;
    } else if (action.op === "forget") {
      w.state.phases[action.host] = null;
    } else if (action.op === "connect") {
      w.state.opened += 1;
      w.state.ended = false;
      w.state.connection = "connecting";
    } else if (
      action.op === "connection" &&
      action.from === "current" &&
      w.state.opened > 0 &&
      !w.state.ended
    ) {
      w.state.connection = action.state;
      w.state.ended = action.state === "closed";
    }
    w.hosts.page.send(action);
  },
  check(w) {
    const snap = w.snapshots.page;
    expect(snap.attribute, "attribute-shows-state").toEqual(snap.state);
    if (snap.state === "ready") {
      assert(
        snap.waits.every((waiter) => waiter.resolved),
        "ready-resolves-waits",
        "the page is ready with a ready() call still waiting",
      );
      assert(
        w.state.phases.every((phase) => settled.has(phase)),
        "ready-means-hosts-settled",
        `the page is ready while hosts report ${JSON.stringify(w.state.phases)}`,
      );
      assert(
        w.state.connection === null ||
          w.state.connection === "live" ||
          w.state.connection === "closed",
        "ready-means-connection-settled",
        `the page is ready while the connection is ${w.state.connection}`,
      );
    }
    for (const waiter of snap.waits) {
      if (waiter.resolved) {
        expect(waiter.resolvedIn, "ready-resolves-in-ready").toEqual("ready");
      }
    }
    for (const waiter of snap.enters) {
      if (waiter.resolved) {
        assert(
          waiter.resolvedIn === "ready" || waiter.resolvedIn === "error",
          "entered-resolves-when-settled",
          `entered() resolved while the page is ${waiter.resolvedIn}`,
        );
      }
      assert(
        waiter.resolved || snap.idle <= waiter.idleBefore,
        "idle-resolves-entered",
        "the page became ready with an entered() call still waiting",
      );
      assert(
        waiter.resolved || snap.state !== "error",
        "error-resolves-entered",
        "the notebook connection failed with an entered() call still waiting",
      );
    }
  },
});
