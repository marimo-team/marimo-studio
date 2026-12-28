import { assert, expect, test } from "vite-plus/test";

import * as Document from "../../packages/studio/src/Document.ts";
import * as Preview from "../../packages/studio/src/Preview.ts";
import * as State from "../../packages/studio/src/State.ts";
import { content, document as record, view } from "../../packages/studio/tests/fixtures.ts";
import { model } from "./model.ts";

const { verify, reach } = await model("LiveEdit");

test.each([0, 2, 7])("settles the latest edit with invalid edit %i", async (invalid) => {
  const result = await verify({ Invalid: invalid, MaxEdits: 7 });
  expect(result).toMatchObject({ status: "success", queuedStates: 0 });
});

// Two agent actions reach a write and a removal, each interleaved with lost
// answers, conflicts, builds, and frames.
test.each([0, 2])(
  "settles with an agent that writes and removes the file, invalid %i",
  async (invalid) => {
    const result = await verify({ Invalid: invalid, MaxEdits: 3, MaxAgent: 2 });
    expect(result).toMatchObject({ status: "success", queuedStates: 0 });
  },
);

test.each([
  ["replaceDraft", "DraftPreserved"],
  ["publishInvalid", "PublishedValid"],
  ["lateFrame", "CurrentFrameOnly"],
])("%s violates %s", async (mutation, invariant) => {
  const result = await verify({ Mutation: mutation, Invalid: 2 });
  expect(result).toMatchObject({ status: "invariant-violation", violation: { name: invariant } });
});

test("a tab that follows the workspace's records hides a draft whose file was removed", async () => {
  const result = await verify({ Mutation: "dropDirtyTab", MaxAgent: 1 });
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "DraftNeverHidden" },
  });
  const actions = result.violation?.trace.map(({ action }) => action);
  expect(actions?.slice(-2)).toEqual(["AgentRemove", "Withdraw"]);
});

test("a reload that starts a new history loses the author's undo", async () => {
  const result = await verify({ Mutation: "resetHistory", MaxAgent: 1 });
  expect(result).toMatchObject({
    status: "invariant-violation",
    violation: { name: "OwnEditsUndoable" },
  });
  const actions = result.violation?.trace.map(({ action }) => action);
  expect(actions).toContain("AgentWrite");
  expect(actions?.at(-1)).toMatch(/^(Reload|Relist)$/);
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

const NAME = "report";
const PATH = "index.html";
const text = (id: unknown) => `<h1>Version ${String(id)}</h1>`;
const revision = (id: unknown) => `sha256:ab${String(id)}`;
const version = (id: unknown) => content({ content: text(id), revision: revision(id) });
const members = (set: unknown): ReadonlyArray<unknown> =>
  typeof set === "object" && set !== null && "elements" in set && Array.isArray(set.elements)
    ? set.elements
    : [];

/** The workspace stream's record of the document, at the revision of text `id`. */
const listed = (id: unknown, path: string = PATH) => ({
  event: "document" as const,
  data: {
    document: record({ id: `${NAME}/${path}`, path, revision: revision(id) }),
  },
});
const removed = { event: "document.removed" as const, data: { id: `${NAME}/${PATH}` } };

/**
 * Drive `Document.transition`, `Preview.transition`, and the Code pane's
 * tabs (`State.reduce`, `State.hold`, `State.sourceDocuments`) through a path
 * the checker found. After each step, check the draft, the base, the failed
 * writes, the conflict, whether the document has a tab, and the visible
 * revision. An agent's removal is a deletion, or with `rename` a move to
 * `page.html`. Returns the document and the last state.
 */
function replay(
  path: Awaited<ReturnType<typeof reach>>,
  { removal = "delete", none = 4 }: { removal?: "delete" | "rename"; none?: number } = {},
) {
  let document = Document.transition(
    Document.Model.Loading(),
    Document.Message.Read({ content: version(0), external: false }),
  );
  let records = [listed(0)].reduce(State.reduce, State.initial());
  let held: ReadonlyMap<string, State.Document> = new Map();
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
          Document.Message.Written({ saved: version(state.saved) }),
        );
        break;
      case "Refuse":
        document = Document.transition(
          document,
          Document.Message.Conflicted({ current: state.present ? version(state.disk) : null }),
        );
        break;
      case "Reread":
      case "Reload":
        document = Document.transition(
          document,
          Document.Message.Read({ content: version(state.disk), external: true }),
        );
        break;
      case "Withdraw":
        records = State.reduce(records, removed);
        if (removal === "rename") {
          records = State.reduce(records, listed(state.disk, "page.html"));
        }
        document = Document.transition(document, Document.Message.Withdrawn());
        break;
      case "Relist":
        records = State.reduce(records, listed(state.disk));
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
      case "AgentWrite":
      case "AgentRemove":
      case "Build":
        break;
      default:
        throw new Error(`Unexpected live edit action ${action}`);
    }
    held = State.hold(held, records, NAME, PATH, Document.pending(document));
    const tabs: ReadonlyArray<string> = State.sourceDocuments(records, NAME, held).map(
      ({ path }) => path,
    );
    expect(tabs.includes(PATH)).toBe(state.tab);
    if (state.tab) {
      assert(document._tag === "Open");
      assert.equal(document.draft, text(state.draft));
      assert.equal(
        document.saved?.content ?? null,
        state.saved === none ? null : text(state.saved),
      );
      assert.deepEqual(
        new Set(document.unconfirmed.map(({ content }) => content)),
        new Set(members(state.unconfirmed).map(text)),
      );
      assert.equal(Document.status(document) === "conflict", state.conflict);
    }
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
  return { document, records, held, last };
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

// Scenarios with a second writer, within two agent actions. None is the base
// of a draft whose record left the workspace.
const agent = { MaxEdits: 3, MaxAgent: 2 };
const none = agent.MaxEdits + agent.MaxAgent + 1;

test.each(["delete", "rename"] as const)(
  "a draft keeps its tab when an agent's %s takes its file away",
  async (removal) => {
    const trace = await reach(String.raw`~listed /\ tab /\ typed > 0`, agent);
    expect(trace.map(({ action }) => action).slice(-2)).toEqual(["AgentRemove", "Withdraw"]);
    const { document, records, held } = replay(trace, { removal, none });
    expect(Document.status(document)).toBe("conflict");
    expect(State.sourceDocuments(records, NAME, held).map(({ path }) => path)).toEqual(
      removal === "rename" ? ["page.html", PATH] : [PATH],
    );
  },
);

test("a draft whose answer was lost keeps its tab when its file is removed", async () => {
  const trace = await reach(String.raw`~present /\ listed /\ unconfirmed # {}`, agent);
  expect(trace.map(({ action }) => action)).toEqual(
    expect.arrayContaining(["LoseResponse", "AgentRemove"]),
  );
  const { document, records } = replay(trace, { none });
  const withdrawn = Document.transition(document, Document.Message.Withdrawn());
  const gone = State.reduce(records, removed);
  const held = State.hold(
    State.hold(new Map(), records, NAME, PATH, Document.pending(document)),
    gone,
    NAME,
    PATH,
    Document.pending(withdrawn),
  );
  expect(Document.status(withdrawn)).toBe("conflict");
  expect(State.sourceDocuments(gone, NAME, held).map(({ path }) => path)).toEqual([PATH]);
});

test("a draft whose file is removed and written again compares itself with the new file", async () => {
  const trace = await reach(String.raw`listed /\ saved = ${none} /\ typed > 0`, agent);
  expect(trace.map(({ action }) => action).slice(-4)).toEqual([
    "AgentRemove",
    "Withdraw",
    "AgentWrite",
    "Relist",
  ]);
  const { document } = replay(trace, { none });
  assert(document._tag === "Open" && document.phase._tag === "Conflict");
  expect(document.phase.current?.content).toBe(text(trace.at(-1)?.state.disk));
});

test("an agent's write after a lost answer is a conflict that keeps the draft", async () => {
  const trace = await reach(
    String.raw`conflict /\ present /\ disk > ${agent.MaxEdits} /\ unconfirmed # {}`,
    agent,
  );
  expect(trace.map(({ action }) => action)).toEqual(
    expect.arrayContaining(["LoseResponse", "AgentWrite"]),
  );
  replay(trace, { none });
});

test("an editor without unsaved edits takes an agent's write", async () => {
  const trace = await reach(String.raw`draft > ${agent.MaxEdits} /\ typed > 0`, agent);
  expect(trace.map(({ action }) => action)).toContain("Reload");
  const { document } = replay(trace, { none });
  expect(Document.status(document)).toBe("external");
});
