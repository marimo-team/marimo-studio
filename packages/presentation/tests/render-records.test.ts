import * as Render from "@marimo-studio/protocol/Render";
import { Schema } from "effect";
import { afterEach, expect, test, vi } from "vite-plus/test";

import * as RenderRecords from "../src/renders/Records.ts";

const ROOT = new URL("http://view.test/report/");

const failed = (code: string, source = "main.typ") => ({
  source,
  state: {
    status: "failed",
    diagnostics: [{ code, severity: "error", message: code, hint: "", source: null }],
  },
  bundle: null,
});

/** A recording whose page shows the state `first`. */
const recording = (first: string) => {
  const listeners = new Set<() => void>();
  let id = first;
  return {
    shown: () => ({ id }),
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    show: (next: string) => {
      id = next;
      for (const listener of listeners) {
        listener();
      }
    },
  };
};

/** Serve `index` beside the page's recordings. */
const serve = (index: unknown) =>
  vi.stubGlobal("fetch", (url: URL) =>
    Promise.resolve(
      url.href === "http://view.test/report/_studio/renders/index.json" && index !== undefined
        ? Response.json(index)
        : new Response(null, { status: 404 }),
    ),
  );

const codesOf = ({ renders }: RenderRecords.Snapshot) =>
  Array.from(renders, ([source, { state }]) => [
    source,
    state.status === "failed" ? state.diagnostics[0]?.code : state.status,
  ]);

const INDEX = {
  schema: 1,
  renders: [
    {
      source: "main.typ",
      sources: [null, "lab"],
      entries: [
        { states: ["default", "default"], record: 0 },
        { states: ["default", "high"], record: 1 },
        { states: ["low", "default"], record: 0 },
      ],
    },
    { source: "card.typ", sources: [], entries: [{ states: [], record: 2 }] },
  ],
  records: [failed("both default"), failed("lab high"), failed("no reads", "card.typ")],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

test("a page shows the render of the states its notebooks show together", async () => {
  serve(INDEX);
  const own = recording("default");
  const lab = recording("default");
  const records = RenderRecords.recorded(
    ROOT,
    new Map([
      [null, Promise.resolve(own)],
      ["lab", Promise.resolve(lab)],
    ]),
  );
  let seen: RenderRecords.Snapshot | undefined;
  const release = records.subscribe((snapshot) => {
    seen = snapshot;
  });
  expect(seen?.ready).toBe(false);
  await vi.waitFor(() => expect(seen?.ready).toBe(true));
  const shown = () => (seen === undefined ? [] : codesOf(seen));
  const card = ["card.typ", "no reads"];
  expect(shown()).toEqual([["main.typ", "both default"], card]);

  lab.show("high");
  expect(shown()).toEqual([["main.typ", "lab high"], card]);
  // The export rendered no such combination.
  own.show("low");
  expect(shown()).toEqual([card]);
  lab.show("default");
  expect(shown()).toEqual([["main.typ", "both default"], card]);

  release();
  own.show("default");
  lab.show("high");
  expect(shown()).toEqual([["main.typ", "both default"], card]);
});

test("recordings or an index that cannot be read leave every render unknown", async () => {
  for (const [index, page] of [
    [undefined, () => Promise.resolve(recording("default"))],
    [INDEX, () => Promise.reject(new Error("gone"))],
  ] as const) {
    serve(index);
    const snapshots: Array<RenderRecords.Snapshot> = [];
    RenderRecords.recorded(ROOT, new Map([[null, page()]])).subscribe((snapshot) =>
      snapshots.push(snapshot),
    );
    await vi.waitFor(() => expect(snapshots.at(-1)).toMatchObject({ ready: true }));
    expect(snapshots.at(-1)?.renders.size).toBe(0);
  }
});

test("a page's renders are ready once every part's are", () => {
  const part = () => {
    let publish = (_snapshot: RenderRecords.Snapshot) => {};
    return {
      records: {
        subscribe: (listener: (snapshot: RenderRecords.Snapshot) => void) => {
          publish = listener;
          return () => {};
        },
      },
      show: (code: string, source: string) =>
        publish({
          ready: true,
          base: ROOT,
          renders: new Map([
            [source, Schema.decodeUnknownSync(Render.Render)(failed(code, source))],
          ]),
        }),
    };
  };
  const [live, recorded] = [part(), part()];
  let seen: RenderRecords.Snapshot | undefined;
  RenderRecords.merged([live.records, recorded.records], ROOT).subscribe((snapshot) => {
    seen = snapshot;
  });

  live.show("live", "main.typ");
  expect(seen?.ready).toBe(false);
  recorded.show("recorded", "card.typ");
  expect(seen?.ready).toBe(true);
  expect(seen === undefined ? [] : codesOf(seen)).toEqual([
    ["main.typ", "live"],
    ["card.typ", "recorded"],
  ]);
});
