import type * as Render from "@marimo-studio/protocol/Render";

import type { Records, Snapshot } from "../src/renders/Records.ts";

/** A render record source the test publishes snapshots to. */
export function fakeRenders(base = new URL("http://view.test/report/")) {
  const listeners = new Set<(snapshot: Snapshot) => void>();
  let current: Snapshot = { ready: false, renders: new Map(), base };
  const records: Records = {
    subscribe: (listener) => {
      listeners.add(listener);
      listener(current);
      return () => listeners.delete(listener);
    },
  };
  return {
    records,
    /** Publish the records of `renders` as a complete snapshot. */
    publish: (...renders: Array<Render.Render>) => {
      current = {
        ready: true,
        renders: new Map(renders.map((render) => [render.source, render] as const)),
        base,
      };
      for (const listener of Array.from(listeners)) {
        listener(current);
      }
    },
    get subscribers() {
      return listeners.size;
    },
  };
}
