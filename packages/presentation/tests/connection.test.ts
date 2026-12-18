import { Deferred, Effect } from "effect";
import { afterEach, describe, expect, test } from "vite-plus/test";

import { Connection } from "../src/Connection.ts";
import { Readiness } from "../src/Readiness.ts";
import { fakeConnection, fakeHost, notebook, pageLayer, snapshot } from "./fake-notebook.ts";

/** Wait for every task already queued, such as a release's close. */
const tasks = () =>
  new Promise((resolve) => {
    setTimeout(resolve, 0);
  });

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
    await host.send(...snapshot({ operations: [...notebook.operations, "studio.widget.read"] }));
    await readiness.ready();

    expect(readiness.diagnostics()).toEqual([]);
    lease.release();
  });
});
