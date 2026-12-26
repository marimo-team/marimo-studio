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

test.each([
  ["falseConflict", "mistaking a confirmed write for an external change"],
  ["lastLost", "forgetting an earlier write whose answer was lost"],
])("%s, %s, stops autosave on the author's own text", async (mutation) => {
  const result = await verify({ Mutation: mutation });
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "OwnWritesAgree" },
  });
  const last = result.violation?.trace.at(-1);
  expect(last?.action).toBe("Reread");
  expect(last?.state.disk).not.toBe(last?.state.draft);
});

const text = (id: unknown) => `<h1>Version ${String(id)}</h1>`;
const revision = (id: unknown) => `sha256:ab${String(id)}`;
const version = (id: unknown) => content({ content: text(id), revision: revision(id) });
const members = (set: unknown): ReadonlyArray<unknown> =>
  typeof set === "object" && set !== null && "elements" in set && Array.isArray(set.elements)
    ? set.elements
    : [];

/**
 * Drive `Document.transition` and `Preview.transition` through a path the
 * checker found, and check the draft, the base, the failed writes, and the
 * visible revision after each step. Returns the document and the last state.
 */
function replay(path: Awaited<ReturnType<typeof reach>>) {
  let document = Document.transition(
    Document.Model.Loading(),
    Document.Message.Read({ content: version(0), external: false }),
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
        document = Document.transition(document, Document.Message.SaveRequested({ again: false }));
        assert(document._tag === "Open" && document.phase._tag === "Saving");
        assert.equal(document.phase.content, text(state.writing));
        break;
      case "LoseResponse":
      case "LoseRequest":
        document = Document.transition(
          document,
          Document.Message.WriteFailed({
            failure: { message: "Lost response", refused: false },
          }),
        );
        break;
      case "Acknowledge":
        document = Document.transition(
          document,
          Document.Message.Written({ saved: version(state.disk) }),
        );
        break;
      case "Refuse":
        document = Document.transition(
          document,
          Document.Message.Conflicted({ current: version(state.disk) }),
        );
        break;
      case "Reread":
        document = Document.transition(
          document,
          Document.Message.Read({ content: version(state.disk), external: true }),
        );
        break;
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
    assert(document._tag === "Open");
    expect(document).toMatchObject({
      draft: text(state.draft),
      saved: { content: text(state.saved) },
    });
    expect(new Set(document.unconfirmed.map(({ content }) => content))).toEqual(
      new Set(members(state.unconfirmed).map(text)),
    );
    expect(Document.status(document) === "conflict").toBe(state.conflict);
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
  return { document, last };
}

test.each([
  [
    "the shell retains the latest draft and ignores a superseded frame",
    String.raw`obsolete # 0 /\ shown = disk /\ unconfirmed # {} /\ draft # disk`,
  ],
  [
    "a reread takes the earlier of two lost writes as the draft's base",
    String.raw`writing = 0 /\ draft # disk /\ disk \in unconfirmed /\ draft \in unconfirmed`,
  ],
])("%s", async (_, scenario) => {
  const { document, last } = replay(await reach(scenario));
  const disk = version(last.disk);
  const read = Document.transition(
    document,
    Document.Message.Read({ content: disk, external: true }),
  );
  expect(Document.status(read)).toBe("unsaved");
  expect(Document.transition(read, Document.Message.SaveRequested({ again: false }))).toMatchObject(
    {
      saved: { revision: disk.revision },
      phase: { _tag: "Saving", content: text(last.typed) },
    },
  );
});
