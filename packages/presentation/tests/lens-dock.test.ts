import { afterEach, beforeEach, describe, expect, test } from "vite-plus/test";

import type { Lease } from "../src/Connection.ts";

import * as Dock from "../src/dock/Dock.ts";
import {
  completed,
  fakeConnection,
  fakeHost,
  notebook,
  run,
  runtime,
  snapshot,
} from "./fake-notebook.ts";

const LENS = ["studio.widget.send", "studio.widget.read", "studio.lens.read"];
const SELECTOR = `[${Dock.DOCK_ATTRIBUTE}]`;

const dock = (runtimeId: string, text: string) => ({
  kind: "dock" as const,
  dock: { runtime_id: runtimeId, media: { mimetype: "text/plain", data: text }, installed: true },
});

/** Resolve once `found` holds for the page's body. */
const until = (found: () => boolean) =>
  new Promise<void>((resolve) => {
    const check = () => {
      if (!found()) {
        return;
      }
      observer.disconnect();
      resolve();
    };
    const observer = new MutationObserver(check);
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    check();
  });

const shown = () => document.body.querySelector<HTMLElement>(SELECTOR);

let lease: Lease;
let host: ReturnType<typeof fakeHost>;

beforeEach(async () => {
  document.body.innerHTML = '<main id="app-shell"></main>';
  lease = fakeConnection().hold();
  host = fakeHost(lease);
  await host.connected();
});

afterEach(() => {
  lease.release();
  document.body.replaceChildren();
});

describe("the page's Lens dock", () => {
  test("mounts the notebook's Lens after the page's content, in an element that takes no room", async () => {
    await host.send(
      ...snapshot({ operations: [...notebook.operations, ...LENS], records: [runtime("rt-1")] }),
    );
    await host.lens(dock("rt-1", "Lens of rt-1"));
    await until(() => shown()?.textContent?.includes("Lens of rt-1") === true);

    const element = shown();
    expect(element?.previousElementSibling?.id).toBe("app-shell");
    expect(element?.closest("#app-shell")).toBeNull();
    expect([element?.style.position, element?.style.height]).toEqual(["fixed", "0px"]);
  });

  test("mounts the new runtime's Lens once the runtime restarts", async () => {
    await host.send(
      ...snapshot({ operations: [...notebook.operations, ...LENS], records: [runtime("rt-1")] }),
    );
    await host.lens(dock("rt-1", "Lens of rt-1"));
    await until(() => shown() !== null);

    await host.send({ ...runtime("rt-2"), id: "c-2" });
    await until(() => shown() === null);
    await host.lens(dock("rt-2", "Lens of rt-2"));
    await until(() => shown()?.textContent?.includes("Lens of rt-2") === true);

    expect(document.body.querySelectorAll(SELECTOR)).toHaveLength(1);
  });

  test("reads again after a run while the runtime holds no Lens", async () => {
    await host.send(
      ...snapshot({ operations: [...notebook.operations, ...LENS], records: [runtime("rt-1")] }),
    );
    await host.lens({ kind: "dock", dock: { runtime_id: "rt-1", media: null, installed: true } });

    await host.send(run("c-2", completed));
    await host.lens(dock("rt-1", "Lens of rt-1"));
    await until(() => shown()?.textContent?.includes("Lens of rt-1") === true);

    expect(document.body.querySelectorAll(SELECTOR)).toHaveLength(1);
  });

  test("removes the dock when the page's connection closes", async () => {
    await host.send(
      ...snapshot({ operations: [...notebook.operations, ...LENS], records: [runtime("rt-1")] }),
    );
    await host.lens(dock("rt-1", "Lens of rt-1"));
    await until(() => shown() !== null);

    lease.release();
    await until(() => shown() === null);

    expect(document.body.querySelectorAll(SELECTOR)).toHaveLength(0);
  });
});
