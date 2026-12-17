import * as Api from "@marimo-studio/protocol/Workspace";
import { describe, expect, test } from "vite-plus/test";

import * as State from "../src/State.ts";
import { build, document, fold, frames, read, snapshot, view, workspace } from "./fixtures.ts";

describe("the workspace stream fixture", () => {
  const state = fold(frames("workspace-events.sse"));

  test("keeps the latest record of each identity", () => {
    expect(state.workspace?.default_view).toBe("report");
    expect(State.views(state).map(({ name, revision }) => [name, revision])).toEqual([
      ["report", "sha256:81bc33"],
    ]);
    expect(State.documents(state, "report").map(({ path, revision }) => [path, revision])).toEqual([
      ["view.toml", "sha256:9a1f20"],
      ["index.html", "sha256:77aa01"],
    ]);
  });

  test("keeps the view's latest build after the stream replaces it", () => {
    expect([...state.builds.keys()]).toEqual(["b-8"]);
    expect(State.buildStatus(State.build(state, "report"))).toEqual({
      kind: "succeeded",
      diagnostics: [],
    });
  });
});

describe("reduce", () => {
  const two = fold(
    snapshot({
      views: [view({ name: "report" }), view({ name: "draft", default: false })],
      documents: [
        document({ id: "report/index.html", view: "report" }),
        document({ id: "draft/index.html", view: "draft" }),
      ],
      builds: [read(Api.Build, "build-running.json"), build({ id: "b-9", view: "draft" })],
    }),
  );

  test("drops a removed view's documents and build with it", () => {
    const state = fold([{ event: "view.removed", id: "c-2", data: { id: "draft" } }], two);
    expect(State.views(state).map(({ name }) => name)).toEqual(["report"]);
    expect(State.documents(state, "draft")).toEqual([]);
    expect(State.build(state, "draft")).toBeUndefined();
    expect(State.documents(state, "report")).toHaveLength(1);
  });

  test("drops a removed document and a removed build", () => {
    const state = fold(
      [
        { event: "document.removed", id: "c-2", data: { id: "draft/index.html" } },
        { event: "build.removed", id: "c-3", data: { id: "b-9" } },
      ],
      two,
    );
    expect(State.documents(state, "draft")).toEqual([]);
    expect(State.build(state, "draft")).toBeUndefined();
  });

  test("starts over at reset", () => {
    const state = fold(
      [{ event: "reset", data: {} }, ...snapshot({ views: [view({ name: "summary" })] })],
      two,
    );
    expect(State.views(state).map(({ name }) => name)).toEqual(["summary"]);
    expect(state.documents.size).toBe(0);
    expect(state.builds.size).toBe(0);
  });

  test("ignores an event it does not know", () => {
    expect(fold([{ event: "comment", id: "c-2", data: { text: "later" } }], two)).toEqual(two);
  });
});

describe("shown", () => {
  const state = fold(
    snapshot({
      workspace: workspace({ default_view: "report" }),
      views: [view({ name: "report" }), view({ name: "draft", default: false })],
    }),
  );

  test("shows the chosen view while it exists", () => {
    expect(State.shown(state, "draft")?.name).toBe("draft");
  });

  test("falls back to the default view when the chosen one is gone", () => {
    expect(State.shown(state, "removed")?.name).toBe("report");
    expect(State.shown(state, null)?.name).toBe("report");
  });

  test("shows nothing for a notebook without views", () => {
    expect(State.shown(fold(snapshot({ views: [] })), null)).toBeNull();
  });
});

describe("a failed build", () => {
  const status = State.buildStatus(fold(snapshot({ builds: [build()] })).builds.get("b-8"));

  test("reports its diagnostics, by the document they name", () => {
    expect(status.kind).toBe("failed");
    expect(State.diagnostics(status, "index.html").map(({ source }) => source)).toEqual([
      { path: "index.html", line: 2, column: 1 },
    ]);
    expect(State.diagnostics(status, "view.toml")).toEqual([]);
  });
});
