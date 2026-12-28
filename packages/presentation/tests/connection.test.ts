import { Deferred, Effect } from "effect";
import { TestClock } from "effect/testing";
import { afterEach, describe, expect, test } from "vite-plus/test";

import type { Lease } from "../src/Connection.ts";
import type { Diagnostic } from "../src/Readiness.ts";

import { Connection } from "../src/Connection.ts";
import { Readiness } from "../src/Readiness.ts";
import {
  clockedConnection,
  fakeConnection,
  fakeHost,
  notebook,
  pageLayer,
  runtime,
  snapshot,
} from "./fake-notebook.ts";

/** Wait for every task already queued, such as a release's close. */
const tasks = () =>
  new Promise((resolve) => {
    setTimeout(resolve, 0);
  });

/** Run tasks until `holds` is true, or fail after many turns. */
const until = async (holds: () => boolean) => {
  for (let turn = 0; turn < 200 && !holds(); turn += 1) {
    await tasks();
  }
  expect(holds()).toBe(true);
};

/** Move the clock of `lease`'s connection by `millis`, in steps of 250 ms. */
const advance = async (lease: Lease, millis: number) => {
  for (let passed = 0; passed < millis; passed += 250) {
    await lease.runtime.runPromise(TestClock.adjust("250 millis"));
    await tasks();
  }
};

const rejections: Array<unknown> = [];
const collect = (reason: unknown) => {
  rejections.push(reason);
};

afterEach(() => {
  process.off("unhandledRejection", collect);
  rejections.length = 0;
  document.body.replaceChildren();
});

describe("the page's connection", () => {
  test("a connection that failed to open holds nothing, so the next one closes on release", async () => {
    const readiness = new Readiness(document.createElement("html"));
    let opens = 0;
    const connection = new Connection({
      adapters: () => {
        opens += 1;
        if (opens === 1) {
          throw new Error("The entry document names no view root.");
        }
        return pageLayer;
      },
      readiness,
      grant: { cells: null, code: true },
      dock: document.body,
    });
    expect(() => connection.hold()).toThrow("names no view root");
    const lease = connection.hold();
    await tasks();
    expect(readiness.state).toBe("connecting");

    const closed = readiness.entered();
    lease.release();
    await closed;

    expect(readiness.state).toBe("ready");
  });

  test("releasing the last hold interrupts what its leases run", async () => {
    const lease = fakeConnection().hold();
    const interrupted = Deferred.makeUnsafe<void>();
    lease.run(
      Effect.never.pipe(Effect.onInterrupt(() => Deferred.succeed(interrupted, undefined))),
      () => {},
    );

    lease.release();

    await expect(Effect.runPromise(Deferred.await(interrupted))).resolves.toBeUndefined();
  });

  test("closing while the notebook goes live leaves no rejection behind", async () => {
    process.on("unhandledRejection", collect);
    const lease = fakeConnection().hold();
    const host = fakeHost(lease);
    await host.connected();

    await host.send(...snapshot());
    lease.release();
    await lease.runtime.dispose();
    await tasks();

    expect(rejections).toEqual([]);
  });

  test("a live notebook whose controls the page cannot read carries a warning", async () => {
    const readiness = new Readiness(document.createElement("html"));
    const lease = fakeConnection(readiness).hold();
    const host = fakeHost(lease);
    await host.connected();
    await host.send(...snapshot());
    await readiness.ready();

    expect(readiness.diagnostics()).toEqual([
      expect.objectContaining({ code: "controls-unread", severity: "warning", scope: "runtime" }),
    ]);
    lease.release();
  });

  test("a live notebook that offers widget reads carries no warning", async () => {
    const readiness = new Readiness(document.createElement("html"));
    const lease = fakeConnection(readiness).hold();
    const host = fakeHost(lease);
    await host.connected();
    await host.send(...snapshot({ operations: readable }));
    await readiness.ready();

    expect(readiness.diagnostics()).toEqual([]);
    lease.release();
  });
});

/** The operations of a notebook whose controls the page reads. */
const readable = [...notebook.operations, "studio.widget.read"];

describe("a page whose notebook host goes away", () => {
  test("says so, reports the connection lost after a while, and recovers when the host answers", async () => {
    const root = document.createElement("html");
    const notices: Array<ReadonlyArray<Diagnostic>> = [];
    const readiness = new Readiness(root, (shown) => notices.push(shown));
    const state = () => root.getAttribute("data-marimo-studio-state");
    const of = (source: string) =>
      readiness.diagnostics().filter((diagnostic) => diagnostic.source === source);
    const lab = clockedConnection(readiness, "lab");
    const theory = clockedConnection(readiness, "theory");
    // Two hosts of the lab share its connection, and the theory has its own.
    const [cell, value, other] = [lab.hold(), lab.hold(), theory.hold()];
    const host = fakeHost(cell);
    expect(fakeHost(value)).toBe(host);
    const running = snapshot({ operations: readable, records: [runtime("rt-1")] });
    await host.connected();
    await host.send(...running);
    await fakeHost(other).connected();
    await fakeHost(other).send(...running);
    await until(() => state() === "ready");

    await host.unavailable(true);
    await host.drop();
    await advance(cell, 1000);
    expect(state()).toBe("loading");
    expect(of("lab")).toEqual([]);

    await advance(cell, 2000);
    expect(state()).toBe("reconnecting");
    expect(of("lab")).toMatchObject([
      { code: "host-unavailable", severity: "warning", scope: "runtime" },
    ]);
    expect(notices.at(-1)).toEqual(of("lab"));

    // The page stays usable on the results it has and the other notebook's.
    await advance(cell, 27_000);
    expect(state()).toBe("ready");
    expect(of("lab")).toMatchObject([
      { code: "host-unavailable", severity: "error", scope: "runtime", hint: expect.any(String) },
    ]);
    expect(of("theory")).toEqual([]);

    await host.unavailable(false);
    const resumed = host.connected();
    await advance(cell, 10_000);
    await resumed;
    await host.send(...running);
    await until(() => readiness.diagnostics().length === 0);
    expect(state()).toBe("ready");
    expect(notices.at(-1)).toEqual([]);
    for (const lease of [cell, value, other]) {
      lease.release();
    }
  });

  test("says the notebook is not running once it stays without a runtime", async () => {
    const root = document.createElement("html");
    const readiness = new Readiness(root);
    const lease = clockedConnection(readiness, "remote").hold();
    const host = fakeHost(lease);
    await host.connected();
    await host.send(...snapshot({ operations: readable }));
    await until(() => root.getAttribute("data-marimo-studio-state") === "ready");
    expect(readiness.diagnostics()).toEqual([]);

    await advance(lease, 3000);
    expect(readiness.diagnostics()).toMatchObject([
      { code: "no-runtime", severity: "warning", scope: "runtime", source: "remote" },
    ]);

    await host.send(runtime("rt-1"));
    await until(() => readiness.diagnostics().length === 0);
    lease.release();
  });
});
