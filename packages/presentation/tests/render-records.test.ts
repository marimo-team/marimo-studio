import * as Render from "@marimo-studio/protocol/Render";
import { Schema } from "effect";
import { expect, test } from "vite-plus/test";

import * as RenderRecords from "../src/renders/Records.ts";

const failed = (code: string) =>
  Schema.decodeSync(Render.Render)({
    source: "main.typ",
    state: {
      status: "failed",
      diagnostics: [{ code, severity: "error", message: code, hint: "", source: null }],
    },
    bundle: null,
  });

const states = () => {
  type Shown = { readonly state: { readonly renders: ReadonlyArray<Render.Render> } };
  const listeners = new Set<(shown: Shown) => void>();
  let shown: Shown = { state: { renders: [failed("first")] } };
  return {
    states: {
      shown: () => shown,
      subscribe: (listener: (shown: Shown) => void) => {
        listeners.add(listener);
        return () => listeners.delete(listener);
      },
    },
    show: (code: string) => {
      shown = { state: { renders: [failed(code)] } };
      for (const listener of listeners) {
        listener(shown);
      }
    },
  };
};

const codeOf = (snapshot: RenderRecords.Snapshot) => {
  const state = snapshot.renders.get("main.typ")?.state;
  return state?.status === "failed" ? state.diagnostics[0]?.code : undefined;
};

test("an exported view's render records follow the state the page shows", async () => {
  const { states: recorded, show } = states();
  const records = RenderRecords.recorded(Promise.resolve(recorded), new URL("http://view.test/"));
  const seen: Array<string | undefined> = [];
  records.subscribe((snapshot) => {
    if (snapshot.ready) {
      seen.push(codeOf(snapshot));
    }
  });
  await Promise.resolve();

  show("second");

  expect(seen).toEqual(["first", "second"]);
});

test("a recording that cannot be read leaves every render unknown", async () => {
  const gone = Promise.reject(new Error("gone"));
  const records = RenderRecords.recorded(gone, new URL("http://view.test/"));
  const snapshots: Array<RenderRecords.Snapshot> = [];
  records.subscribe((snapshot) => snapshots.push(snapshot));
  await gone.catch(() => undefined);
  await Promise.resolve();

  expect(snapshots.at(-1)).toMatchObject({ ready: true });
  expect(snapshots.at(-1)?.renders.size).toBe(0);
});
