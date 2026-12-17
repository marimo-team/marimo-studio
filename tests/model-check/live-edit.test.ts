import { assert, expect, test } from "vite-plus/test";

import * as Document from "../../packages/studio/src/Document.ts";
import * as Preview from "../../packages/studio/src/Preview.ts";
import { content, view } from "../../packages/studio/tests/fixtures.ts";
import { model } from "./model.ts";

const { verify, reach } = await model("LiveEdit");

test.each([0, 2, 7])("settles the latest edit with invalid edit %i", async (invalid) => {
  const result = await verify({ Invalid: invalid, MaxEdits: 7 });
  expect(result).toMatchObject({ status: "success", queuedStates: 0 });
});

test.each([
  ["replaceDraft", "DraftPreserved"],
  ["publishInvalid", "PublishedValid"],
  ["lateFrame", "CurrentFrameOnly"],
])("%s violates %s", async (mutation, invariant) => {
  const result = await verify({ Mutation: mutation, Invalid: 2 });
  expect(result).toMatchObject({ status: "invariant-violation", violation: { name: invariant } });
});

test("dropping an edit during a build can strand the old preview", async () => {
  const result = await verify({ Mutation: "dropBuild" });
  expect(result).toMatchObject({ status: "liveness-violation", violation: { name: "Converges" } });
  const last = result.violation?.trace.at(-1)?.state;
  expect(last?.disk).toBe(last?.typed);
  expect(last?.shown).not.toBe(last?.disk);
});

test("mistaking a confirmed write for an external change strands a newer draft", async () => {
  const result = await verify({ Mutation: "falseConflict" });
  expect(result).toMatchObject({ status: "liveness-violation", violation: { name: "Converges" } });
  const last = result.violation?.trace.at(-1)?.state;
  expect(last?.lost).toBe(true);
  expect(last?.disk).not.toBe(last?.draft);
});

test("the shell retains the latest draft and ignores a superseded frame", async () => {
  const path = await reach(String.raw`obsolete # 0 /\ shown = disk /\ lost /\ draft # disk`);
  const text = (id: unknown) => `<h1>Version ${String(id)}</h1>`;
  const revision = (id: unknown) => `sha256:ab${String(id)}`;
  let document = Document.transition(
    Document.Model.Loading(),
    Document.Message.Read({
      content: content({ content: text(0), revision: revision(0) }),
      external: false,
    }),
  );
  let preview = Preview.initial;
  const keys = new Map<string, number>();
  for (const { action, state } of path) {
    switch (action) {
      case "Edit":
        document = Document.transition(
          document,
          Document.Message.Edited({ draft: text(state.typed) }),
        );
        break;
      case "Save":
        document = Document.transition(document, Document.Message.SaveRequested());
        assert(document._tag === "Open" && document.phase._tag === "Saving");
        assert.equal(document.phase.content, text(state.writing));
        break;
      case "LoseResponse":
        document = Document.transition(
          document,
          Document.Message.WriteFailed({ message: "Lost response" }),
        );
        break;
      case "Acknowledge": {
        const disk = content({ content: text(state.disk), revision: revision(state.disk) });
        document = Document.transition(document, Document.Message.Written({ saved: disk }));
        break;
      }
      case "Finish":
        preview = Preview.transition(preview, { kind: "requested" });
        break;
      case "Launch": {
        const at = view({ revision: revision(state.published) }).revision;
        assert.isNotNull(at);
        preview = Preview.transition(preview, { kind: "launched", revision: at, url: "/open" });
        assert(preview.phase.kind === "loading");
        keys.set(at, preview.phase.frame.key);
        break;
      }
      case "Ready": {
        const key = keys.get(revision(state.shown));
        assert.isDefined(key);
        preview = Preview.transition(preview, { kind: "shown", key });
        break;
      }
      case undefined:
      case "Commit":
      case "Build":
        break;
      default:
        throw new Error(`Unexpected live edit action ${action}`);
    }
    expect(document).toMatchObject({
      draft: text(state.draft),
      saved: { content: text(state.saved) },
    });
    const loading = preview.phase.kind === "loading" ? preview.phase.frame.revision : revision(0);
    const obsolete = keys.get(revision(state.obsolete));
    if (obsolete !== undefined) {
      assert.deepEqual(Preview.transition(preview, { kind: "shown", key: obsolete }), preview);
    }
    expect(loading).toBe(revision(state.loading));
    expect(preview.shown?.revision ?? revision(0)).toBe(revision(state.shown));
  }
  const last = path.at(-1)?.state;
  assert.isDefined(last);
  const disk = content({ content: text(last.disk), revision: revision(last.disk) });
  document = Document.transition(
    document,
    Document.Message.Read({ content: disk, external: true }),
  );
  expect(Document.status(document)).toBe("unsaved");
  expect(Document.transition(document, Document.Message.SaveRequested())).toMatchObject({
    saved: { revision: disk.revision },
    phase: { _tag: "Saving", content: text(last.typed) },
  });
});
