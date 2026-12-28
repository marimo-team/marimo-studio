import { describe, layer } from "@effect/vitest";
import * as View from "@marimo-studio/protocol/View";
import * as Api from "@marimo-studio/protocol/Workspace";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Arbitrary, Effect, Fiber, Schema } from "effect";
import { AtomRegistry } from "effect/reactivity";
import { TestClock } from "effect/testing";
import { expect, test } from "vite-plus/test";

import * as Document from "../src/Document.ts";
import * as Workspace from "../src/Workspace.ts";
import { content, document, read, snapshot } from "./fixtures.ts";
import * as Server from "./Server.ts";

const disk = content;
const opened = Document.transition(
  Document.Model.Loading(),
  Document.Message.Read({ content: disk(), external: false }),
);
const edited = Document.transition(opened, Document.Message.Edited({ draft: "<h1>Revenue</h1>" }));

/** The version on disk a conflict carries. */
const conflictOf = (model: Document.Model) =>
  model._tag === "Open" && model.phase._tag === "Conflict" ? model.phase.current : undefined;

describe("transition", () => {
  test("a read document is saved, with the draft equal to the text on disk", () => {
    expect(Document.status(opened)).toBe("saved");
    expect(Document.dirty(opened)).toBe(false);
  });

  test("an edit makes the draft unsaved until it is written", () => {
    expect(Document.status(edited)).toBe("unsaved");
    const writing = Document.transition(edited, Document.Message.SaveRequested({ again: false }));
    expect(Document.status(writing)).toBe("saving");
    const written = Document.transition(
      writing,
      Document.Message.Written({
        saved: { revision: disk({ revision: "sha256:77" }).revision, content: "<h1>Revenue</h1>" },
      }),
    );
    expect(Document.status(written)).toBe("saved");
  });

  test("a change on disk replaces a draft without unsaved edits", () => {
    const changed = Document.transition(
      opened,
      Document.Message.Read({
        content: disk({ revision: "sha256:88", content: "<h1>Costs</h1>" }),
        external: true,
      }),
    );
    expect(Document.status(changed)).toBe("external");
    expect(changed._tag === "Open" && changed.draft).toBe("<h1>Costs</h1>");
  });

  test("a change on disk makes a draft with unsaved edits a conflict that keeps the edits", () => {
    const changed = Document.transition(
      edited,
      Document.Message.Read({
        content: disk({ revision: "sha256:88", content: "<h1>Costs</h1>" }),
        external: true,
      }),
    );
    expect(Document.status(changed)).toBe("conflict");
    expect(changed._tag === "Open" && changed.draft).toBe("<h1>Revenue</h1>");
    expect(conflictOf(changed)?.content).toBe("<h1>Costs</h1>");
  });

  test("a second change on disk updates the conflict and keeps the edits", () => {
    const changed = [
      disk({ revision: "sha256:88", content: "<h1>Costs</h1>" }),
      disk({ revision: "sha256:99", content: "<h1>Margins</h1>" }),
    ].reduce(
      (model, content) =>
        Document.transition(model, Document.Message.Read({ content, external: true })),
      edited,
    );
    expect(Document.status(changed)).toBe("conflict");
    expect(changed._tag === "Open" && changed.draft).toBe("<h1>Revenue</h1>");
    expect(conflictOf(changed)?.content).toBe("<h1>Margins</h1>");
  });

  test("taking a removed file drops the draft and leaves the document unavailable", () => {
    const removed = Document.transition(edited, Document.Message.Conflicted({ current: null }));
    const taken = Document.transition(removed, Document.Message.SavedVersionTaken());
    expect(Document.status(taken)).toBe("unavailable");
  });

  test("an overwrite on its way closes the conflict to taking the version on disk", () => {
    const current = {
      revision: disk({ revision: "sha256:88" }).revision,
      content: "<h1>Costs</h1>",
    };
    const overwriting = [
      Document.Message.Conflicted({ current }),
      Document.Message.OverwriteRequested({ revision: current.revision }),
      Document.Message.SavedVersionTaken(),
    ].reduce(Document.transition, edited);
    expect(Document.status(overwriting)).toBe("saving");
    expect(overwriting._tag === "Open" && overwriting.draft).toBe("<h1>Revenue</h1>");
  });

  test("taking the saved version drops the draft for the version on disk", () => {
    const conflicted = Document.transition(
      edited,
      Document.Message.Conflicted({
        current: { revision: disk({ revision: "sha256:88" }).revision, content: "<h1>Costs</h1>" },
      }),
    );
    const taken = Document.transition(conflicted, Document.Message.SavedVersionTaken());
    expect(Document.status(taken)).toBe("external");
    expect(taken._tag === "Open" && taken.draft).toBe("<h1>Costs</h1>");
  });

  test("a read-only document ignores edits", () => {
    const readOnly = Document.transition(
      Document.Model.Loading(),
      Document.Message.Read({ content: disk({ access: "read" }), external: false }),
    );
    expect(Document.transition(readOnly, Document.Message.Edited({ draft: "x" }))).toEqual(
      readOnly,
    );
  });
});

const address = new Workspace.Address({
  view: View.ViewName.make("report"),
  path: Api.DocumentPath.make("index.html"),
});

/** A document model over the fake server, opened at the fixture's text. */
const open = Effect.gen(function* () {
  const server = yield* Server.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  yield* server.connected;
  yield* server.send(
    ...snapshot({
      documents: [
        document({ id: "report/index.html", path: "index.html", revision: "sha256:e3b0c442" }),
      ],
    }),
  );
  const model = yield* Effect.forkChild(Document.make(address));
  const request = yield* server.answer({ kind: "accept", body: disk() });
  // oxlint-disable-next-line vitest/no-standalone-expect -- each test yields this setup.
  expect(request).toMatchObject({
    operation: "document.read",
    params: { view: "report", path: "index.html" },
  });
  const opened = yield* Fiber.join(model);
  // The stream's first record reaches the model before the author acts.
  yield* settle;
  return { server, registry, document: opened };
});

/** Wait until the model's status is `status`. */
const until = (
  registry: AtomRegistry.AtomRegistry,
  model: Document.Interface,
  status: Document.Status,
) =>
  Effect.callback<Document.Model>((resume) => {
    const stop = registry.subscribe(
      model.model,
      (value) => {
        if (Document.status(value) === status) {
          resume(Effect.succeed(value));
        }
      },
      { immediate: true },
    );
    return Effect.sync(stop);
  });

layer(Server.workspaceLayer, { buildPerTest: true })("make", (it) => {
  it.effect("writes an edit 350 ms after the last keystroke against the revision it read", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Rev</h1>");
      yield* TestClock.adjust("200 millis");
      model.edit("<h1>Revenue</h1>");
      yield* TestClock.adjust("350 millis");
      const write = yield* server.answer({
        kind: "accept",
        body: document({ revision: "sha256:77aa01" }),
      });
      expect(write).toMatchObject({
        operation: "document.write",
        ifMatch: "sha256:e3b0c442",
        payload: { content: "<h1>Revenue</h1>" },
      });
      yield* until(registry, model, "saved");
    }),
  );

  it.effect("shows the version on disk when a write meets a newer revision", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      model.save();
      const problem = read(Api.SourceConflictProblem, "problems/source-conflict.json");
      yield* server.answer({ kind: "reject", problem });
      const conflicted = yield* until(registry, model, "conflict");
      expect(conflictOf(conflicted)?.content).toBe(problem.document?.content);
      const version = conflictOf(conflicted);
      if (!version) {
        throw new Error("Expected a conflict with a saved version");
      }
      model.overwrite(version.revision);
      const overwrite = yield* server.answer({
        kind: "accept",
        body: document({ revision: "sha256:99" }),
      });
      expect(overwrite.ifMatch).toBe(problem.document?.revision);
      expect(overwrite.payload).toEqual({ content: "<h1>Revenue</h1>" });
      yield* until(registry, model, "saved");
    }),
  );

  it.effect("keeps a new conflict when an overwrite was approved during a reread", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("my draft");
      model.save();
      const problem = read(Api.SourceConflictProblem, "problems/source-conflict.json");
      yield* server.answer({ kind: "reject", problem });
      const approved = conflictOf(yield* until(registry, model, "conflict"));
      if (!approved) {
        throw new Error("Expected a conflict with a saved version");
      }
      yield* server.send({
        event: "document",
        id: "c-2",
        data: { document: document({ revision: "sha256:88" }) },
      });
      yield* server.received(({ operation }) => operation === "document.read");
      model.overwrite(approved.revision);
      const newer = disk({ revision: "sha256:88", content: "newer edit" });
      yield* server.answer({ kind: "accept", body: newer });
      yield* TestClock.adjust("350 millis");
      expect(yield* server.waiting).toEqual([]);
      expect(conflictOf(registry.get(model.model))?.content).toBe("newer edit");
      model.overwrite(newer.revision);
      expect((yield* server.received(() => true)).ifMatch).toBe(newer.revision);
    }),
  );

  it.effect("follows changes received while opening a document", () =>
    Effect.gen(function* () {
      const server = yield* Server.Service;
      const registry = yield* AtomRegistry.AtomRegistry;
      const service = yield* Workspace.Service;
      yield* server.connected;
      yield* server.send(...snapshot({ documents: [document()] }));
      yield* AtomRegistry.getResult(registry, service.state);
      const opening = yield* Effect.forkChild(Document.make(address));
      yield* server.received(({ operation }) => operation === "document.read");
      yield* server.send({
        event: "document",
        id: "c-2",
        data: { document: document({ revision: "sha256:88" }) },
      });
      yield* settle;
      yield* server.answer({ kind: "accept", body: disk() });
      const model = yield* Fiber.join(opening);
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:88", content: "updated" }),
      });
      expect(yield* until(registry, model, "external")).toMatchObject({ draft: "updated" });
    }),
  );

  it.effect("retains the draft when a file disappears and follows its return", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("my draft");
      yield* server.send({
        event: "document",
        id: "c-2",
        data: { document: document({ revision: null }) },
      });
      const removed = yield* until(registry, model, "conflict");
      expect(conflictOf(removed)).toBeNull();
      yield* TestClock.adjust("350 millis");
      expect(yield* server.waiting).toEqual([]);
      yield* server.send({
        event: "document",
        id: "c-3",
        data: { document: document({ revision: disk().revision }) },
      });
      yield* server.answer({ kind: "accept", body: disk() });
      expect(yield* until(registry, model, "unsaved")).toMatchObject({ draft: "my draft" });
    }),
  );

  it.effect("respects read-only access when the file contents stay the same", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      yield* settle;
      yield* server.send({
        event: "document",
        id: "c-2",
        data: { document: document({ access: "read" }) },
      });
      yield* settle;
      model.edit("forbidden");
      model.save();
      yield* TestClock.adjust("350 millis");
      expect(registry.get(model.model)).toMatchObject({ access: "read", draft: disk().content });
      expect(yield* server.waiting).toEqual([]);
    }),
  );

  it.effect("reads a document again when it changes on disk while it has no unsaved edits", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      yield* server.send({
        event: "document",
        id: "c-2",
        data: {
          document: document({
            id: "report/index.html",
            path: "index.html",
            revision: "sha256:88",
          }),
        },
      });
      const reread = yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:88", content: "<h1>Costs</h1>" }),
      });
      expect(reread.operation).toBe("document.read");
      const updated = yield* until(registry, model, "external");
      expect(updated._tag === "Open" && updated.draft).toBe("<h1>Costs</h1>");
    }),
  );

  it.effect("clears a failed read once the file returns to the version the editor holds", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const record = (revision: string) => ({
        event: "document",
        data: { document: document({ id: "report/index.html", path: "index.html", revision }) },
      });
      yield* server.send(record("sha256:16"));
      yield* server.answer({
        kind: "reject",
        problem: Problems.InvalidRequestProblem.make({
          detail: "index.html in view 'report' must be UTF-8 text.",
        }),
      });
      yield* until(registry, model, "stale");
      yield* server.send(record("sha256:e3b0c442"));
      const reread = yield* server.answer({ kind: "accept", body: disk() });
      expect(reread.operation).toBe("document.read");
      yield* until(registry, model, "saved");
    }),
  );

  it.effect("keeps unsaved edits as a conflict when the document changes on disk", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      yield* server.send({
        event: "document",
        id: "c-2",
        data: {
          document: document({
            id: "report/index.html",
            path: "index.html",
            revision: "sha256:88",
          }),
        },
      });
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:88", content: "<h1>Costs</h1>" }),
      });
      const conflicted = yield* until(registry, model, "conflict");
      expect(conflicted._tag === "Open" && conflicted.draft).toBe("<h1>Revenue</h1>");
      model.takeSaved();
      const taken = yield* until(registry, model, "external");
      expect(taken._tag === "Open" && taken.draft).toBe("<h1>Costs</h1>");
    }),
  );

  it.effect(
    "keeps unsaved edits without a conflict when the file on disk returns to their base",
    () =>
      Effect.gen(function* () {
        const { server, registry, document: model } = yield* open;
        model.edit("<h1>Revenue</h1>");
        const base = disk();
        const changed = (revision: string) =>
          server.send({
            event: "document",
            id: `c-${revision}`,
            data: { document: document({ id: "report/index.html", path: "index.html", revision }) },
          });
        yield* changed("sha256:88");
        yield* server.answer({
          kind: "accept",
          body: disk({ revision: "sha256:88", content: "<h1>Costs</h1>" }),
        });
        yield* until(registry, model, "conflict");
        yield* changed(base.revision);
        yield* server.answer({ kind: "accept", body: base });
        const settled = yield* until(registry, model, "unsaved");
        expect(settled._tag === "Open" && [settled.draft, settled.saved?.revision]).toEqual([
          "<h1>Revenue</h1>",
          base.revision,
        ]);
      }),
  );

  /** Report `revision` for the document on the workspace stream. */
  const announce = (server: Server.Interface, revision: string | null) =>
    server.send({
      event: "document",
      id: `c-${revision}`,
      data: { document: document({ id: "report/index.html", path: "index.html", revision }) },
    });

  /** The request waiting longest, once every woken fiber has run. */
  const nextRequest = (server: Server.Interface) =>
    Effect.map(Effect.andThen(settle, server.waiting), ([request]) => request);

  it.effect("holds a draft whose record left the view in conflict with a file that returns", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("my draft");
      yield* server.send({
        event: "document.removed",
        id: "c-2",
        data: { id: "report/index.html" },
      });
      expect(conflictOf(yield* until(registry, model, "conflict"))).toBeNull();
      yield* TestClock.adjust("350 millis");
      expect(yield* nextRequest(server)).toBeUndefined();
      yield* announce(server, base.revision);
      yield* server.answer({ kind: "accept", body: base });
      yield* TestClock.adjust("350 millis");
      expect(yield* nextRequest(server)).toBeUndefined();
      expect(registry.get(model.model)).toMatchObject({
        draft: "my draft",
        phase: { _tag: "Conflict", current: { revision: base.revision } },
      });
      model.overwrite(base.revision);
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: base.revision,
        payload: { content: "my draft" },
      });
    }),
  );

  it.effect("a queued autosave cannot follow a path into a recreated view", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      yield* announce(server, "sha256:88");
      yield* server.received(({ operation }) => operation === "document.read");
      model.edit("my draft");
      yield* TestClock.adjust("350 millis");
      yield* server.send({ event: "view.removed", id: "c-3", data: { id: "report" } });
      yield* settle;
      yield* announce(server, base.revision);
      yield* settle;
      yield* server.answer({ kind: "accept", body: base });
      expect(yield* nextRequest(server)).toMatchObject({ operation: "document.read" });
      yield* server.answer({ kind: "accept", body: base });
      yield* TestClock.adjust("350 millis");
      expect(yield* nextRequest(server)).toBeUndefined();
      expect(registry.get(model.model)).toMatchObject({
        draft: "my draft",
        phase: { _tag: "Conflict", current: { revision: base.revision } },
      });
    }),
  );

  it.effect(
    "reads a document again when its view returns after leaving without unsaved edits",
    () =>
      Effect.gen(function* () {
        const { server, registry, document: model } = yield* open;
        yield* server.send({ event: "view.removed", id: "c-2", data: { id: "report" } });
        yield* until(registry, model, "unavailable");
        expect(yield* nextRequest(server)).toBeUndefined();
        yield* announce(server, "sha256:88");
        yield* server.answer({
          kind: "accept",
          body: disk({ revision: "sha256:88", content: "<h1>Costs</h1>" }),
        });
        expect(yield* until(registry, model, "external")).toMatchObject({
          draft: "<h1>Costs</h1>",
        });
      }),
  );

  it.effect("writes an edit made during a write as soon as the write is answered", () =>
    Effect.gen(function* () {
      const { server, document: model } = yield* open;
      model.edit("<h1>Rev</h1>");
      model.save();
      yield* server.received(({ operation }) => operation === "document.write");
      model.edit("<h1>Revenue</h1>");
      yield* TestClock.adjust("350 millis");
      yield* server.answer({ kind: "accept", body: document({ revision: "sha256:2" }) });
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: "sha256:2",
        payload: { content: "<h1>Revenue</h1>" },
      });
    }),
  );

  it.effect("writes an edit made during a write 350 ms after the edit, not after the answer", () =>
    Effect.gen(function* () {
      const { server, document: model } = yield* open;
      model.edit("<h1>Rev</h1>");
      model.save();
      yield* server.received(({ operation }) => operation === "document.write");
      model.edit("<h1>Revenue</h1>");
      yield* TestClock.adjust("200 millis");
      yield* server.answer({ kind: "accept", body: document({ revision: "sha256:2" }) });
      yield* TestClock.adjust("149 millis");
      expect(yield* nextRequest(server)).toBeUndefined();
      yield* TestClock.adjust("1 millis");
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: "sha256:2",
        payload: { content: "<h1>Revenue</h1>" },
      });
    }),
  );

  it.effect("typing again supersedes an autosave queued behind a slow write", () =>
    Effect.gen(function* () {
      const { server, document: model } = yield* open;
      model.edit("first");
      model.save();
      yield* server.received(({ operation }) => operation === "document.write");
      model.edit("second");
      yield* TestClock.adjust("350 millis");
      model.edit("third");
      yield* server.answer({ kind: "accept", body: document({ revision: "sha256:2" }) });
      yield* TestClock.adjust("349 millis");
      expect(yield* nextRequest(server)).toBeUndefined();
      yield* TestClock.adjust("1 millis");
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: "sha256:2",
        payload: { content: "third" },
      });
    }),
  );

  it.effect("writes edits held through a conflict as soon as the file returns to their base", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("<h1>Revenue</h1>");
      yield* announce(server, "sha256:88");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:88", content: "<h1>Costs</h1>" }),
      });
      yield* until(registry, model, "conflict");
      yield* TestClock.adjust("350 millis");
      yield* announce(server, base.revision);
      yield* server.answer({ kind: "accept", body: base });
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: base.revision,
        payload: { content: "<h1>Revenue</h1>" },
      });
    }),
  );

  it.effect("writes edits held while the file was gone as soon as it returns at their base", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("<h1>Revenue</h1>");
      yield* announce(server, null);
      yield* until(registry, model, "conflict");
      yield* TestClock.adjust("350 millis");
      yield* announce(server, base.revision);
      yield* server.answer({ kind: "accept", body: base });
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: base.revision,
        payload: { content: "<h1>Revenue</h1>" },
      });
    }),
  );

  it.effect("stays saved when the stream reports its own earlier write late", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      yield* settle;
      model.edit("<h1>Rev</h1>");
      model.save();
      yield* server.received(({ operation }) => operation === "document.write");
      model.edit("<h1>Revenue</h1>");
      model.save();
      yield* server.answer({ kind: "accept", body: document({ revision: "sha256:2" }) });
      const second = yield* server.received(({ operation }) => operation === "document.write");
      expect(second.ifMatch).toBe("sha256:2");
      yield* server.answer({ kind: "accept", body: document({ revision: "sha256:3" }) });
      yield* until(registry, model, "saved");
      yield* announce(server, "sha256:2");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:3", content: "<h1>Revenue</h1>" }),
      });
      yield* settle;
      expect(registry.get(model.model)).toMatchObject({ external: false, replaced: 0 });
      expect(Document.status(registry.get(model.model))).toBe("saved");
    }),
  );

  it.effect("clears a write's failure once its text turns out to be on disk", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      model.save();
      yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      yield* announce(server, "sha256:2");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:2", content: "<h1>Revenue</h1>" }),
      });
      yield* settle;
      expect(Document.status(registry.get(model.model))).toBe("saved");
    }),
  );

  it.effect("continues from a write whose answer was lost when its text is on disk", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Rev</h1>");
      model.save();
      yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      model.edit("<h1>Revenue</h1>");
      yield* announce(server, "sha256:2");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:2", content: "<h1>Rev</h1>" }),
      });
      expect(Document.status(yield* until(registry, model, "unsaved"))).toBe("unsaved");
      expect(yield* nextRequest(server)).toBeUndefined();
      yield* TestClock.adjust("350 millis");
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: "sha256:2",
        payload: { content: "<h1>Revenue</h1>" },
      });
    }),
  );

  it.effect("writes an undo to the base made after a write whose answer was lost", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("<h1>Revenue</h1>");
      model.save();
      yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      model.edit(base.content);
      yield* announce(server, "sha256:2");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:2", content: "<h1>Revenue</h1>" }),
      });
      expect(yield* until(registry, model, "unsaved")).toMatchObject({ draft: base.content });
      yield* TestClock.adjust("350 millis");
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: "sha256:2",
        payload: { content: base.content },
      });
    }),
  );

  it.effect("writes an undo to the base over its own lost write before the stream reports it", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("<h1>Revenue</h1>");
      model.save();
      yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      model.edit(base.content);
      yield* TestClock.adjust("350 millis");
      const undo = yield* server.answer({
        kind: "reject",
        problem: Api.SourceConflictProblem.make({
          document: disk({ revision: "sha256:2", content: "<h1>Revenue</h1>" }),
        }),
      });
      expect(undo).toMatchObject({ ifMatch: base.revision, payload: { content: base.content } });
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: "sha256:2",
        payload: { content: base.content },
      });
    }),
  );

  it.effect("keeps an undo to the base in conflict with another writer's version", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("<h1>Revenue</h1>");
      model.save();
      yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      model.edit(base.content);
      yield* announce(server, "sha256:3");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:3", content: "<h1>Costs</h1>" }),
      });
      const conflicted = yield* until(registry, model, "conflict");
      expect(conflicted).toMatchObject({ draft: base.content });
      expect(conflictOf(conflicted)?.content).toBe("<h1>Costs</h1>");
      yield* TestClock.adjust("350 millis");
      expect(yield* nextRequest(server)).toBeUndefined();
    }),
  );

  it.effect("resends a write whose answer was lost under the same idempotency key", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      model.save();
      const lost = yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      model.save();
      const retry = yield* server.answer({
        kind: "accept",
        body: document({ revision: "sha256:2" }),
      });
      expect(retry).toMatchObject({ ifMatch: lost.ifMatch, payload: lost.payload });
      expect(retry.idempotencyKey).toBe(lost.idempotencyKey);
      yield* until(registry, model, "saved");
    }),
  );

  // The gateway answers a key it holds a receipt for with the receipt, and
  // revisions name their text, so a redo repeats the lost write's request.
  it.effect("writes a redo of a lost write that a reread confirmed under a new key", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("<h1>Revenue</h1>");
      model.save();
      const lost = yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      yield* announce(server, "sha256:2");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:2", content: "<h1>Revenue</h1>" }),
      });
      yield* until(registry, model, "saved");
      model.edit(base.content);
      model.save();
      yield* server.answer({ kind: "accept", body: document({ revision: base.revision }) });
      yield* until(registry, model, "saved");
      model.edit("<h1>Revenue</h1>");
      model.save();
      const redo = yield* server.received(({ operation }) => operation === "document.write");
      expect(redo).toMatchObject({ ifMatch: lost.ifMatch, payload: lost.payload });
      expect(redo.idempotencyKey).not.toBe(lost.idempotencyKey);
    }),
  );

  it.effect("continues from the earlier of two lost writes when its text is on disk", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("<h1>Rev</h1>");
      model.save();
      yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      model.edit("<h1>Revenue</h1>");
      model.save();
      // The gateway refuses this write, which no longer matches the file, and the answer is lost.
      const refused = yield* server.answer({
        kind: "drop",
        body: document({ revision: "sha256:2" }),
      });
      expect(refused).toMatchObject({
        ifMatch: base.revision,
        payload: { content: "<h1>Revenue</h1>" },
      });
      yield* until(registry, model, "not-saved");
      yield* announce(server, "sha256:2");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:2", content: "<h1>Rev</h1>" }),
      });
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: "sha256:2",
        payload: { content: "<h1>Revenue</h1>" },
      });
      expect(Document.status(registry.get(model.model))).toBe("saving");
    }),
  );

  it.effect("writes the draft at once when an overwrite finds the file back at its base", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      const base = disk();
      model.edit("<h1>Mine</h1>");
      model.save();
      const problem = read(Api.SourceConflictProblem, "problems/source-conflict.json");
      yield* server.answer({ kind: "reject", problem });
      const version = conflictOf(yield* until(registry, model, "conflict"));
      if (!version) {
        throw new Error("Expected a conflict with a saved version");
      }
      model.overwrite(version.revision);
      yield* server.answer({
        kind: "reject",
        problem: Api.SourceConflictProblem.make({ document: base }),
      });
      expect(yield* nextRequest(server)).toMatchObject({
        operation: "document.write",
        ifMatch: base.revision,
        payload: { content: "<h1>Mine</h1>" },
      });
    }),
  );

  it.effect("reports a write that failed and keeps the draft", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      model.save();
      yield* server.answer({
        kind: "reject",
        problem: Problems.ForbiddenProblem.make({ detail: "index.html is read-only" }),
      });
      const failed = yield* until(registry, model, "not-saved");
      expect(failed._tag === "Open" && [failed.error, failed.draft]).toEqual([
        { message: "index.html is read-only", refused: true },
        "<h1>Revenue</h1>",
      ]);
    }),
  );

  it.effect("sends a write that never arrived again once the server answers", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      yield* TestClock.adjust("350 millis");
      const lost = yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      yield* TestClock.adjust("5 seconds");
      yield* server.received(({ operation }) => operation === "document.write");
      // The failure stays in view while Studio tries by itself.
      expect(Document.status(registry.get(model.model))).toBe("not-saved");
      const again = yield* server.answer({
        kind: "accept",
        body: document({ revision: "sha256:2" }),
      });
      expect(again).toMatchObject({ operation: "document.write", payload: lost.payload });
      expect(again.idempotencyKey).toBe(lost.idempotencyKey);
      yield* until(registry, model, "saved");
    }),
  );

  it.effect("finds a write whose answer was lost on disk and does not repeat it", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      model.save();
      yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      yield* announce(server, "sha256:2");
      const reread = yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:2", content: "<h1>Revenue</h1>" }),
      });
      expect(reread.operation).toBe("document.read");
      yield* until(registry, model, "saved");
      yield* TestClock.adjust("10 seconds");
      expect(yield* nextRequest(server)).toBeUndefined();
    }),
  );

  it.effect("stops trying once another writer changed the file", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      model.save();
      yield* server.answer({ kind: "drop", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "not-saved");
      yield* announce(server, "sha256:3");
      yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:3", content: "<h1>Costs</h1>" }),
      });
      expect(yield* until(registry, model, "conflict")).toMatchObject({
        draft: "<h1>Revenue</h1>",
      });
      yield* TestClock.adjust("10 seconds");
      expect(yield* nextRequest(server)).toBeUndefined();
    }),
  );

  it.effect("sends a write the server refused again only when the author asks", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      model.edit("<h1>Revenue</h1>");
      yield* TestClock.adjust("350 millis");
      yield* server.answer({ kind: "reject", problem: Problems.ForbiddenProblem.make() });
      yield* until(registry, model, "not-saved");
      yield* TestClock.adjust("10 seconds");
      expect(yield* nextRequest(server)).toBeUndefined();

      model.retry();
      yield* server.answer({ kind: "accept", body: document({ revision: "sha256:2" }) });
      yield* until(registry, model, "saved");
    }),
  );

  /**
   * A document whose first read failed with `problem`, and the read that
   * follows the workspace's first report of it too.
   */
  const unopened = Effect.fnUntraced(function* (problem: Server.Problem) {
    const server = yield* Server.Service;
    const registry = yield* AtomRegistry.AtomRegistry;
    yield* server.connected;
    yield* server.send(
      ...snapshot({
        documents: [
          document({ id: "report/index.html", path: "index.html", revision: disk().revision }),
        ],
      }),
    );
    const making = yield* Effect.forkChild(Document.make(address));
    yield* server.answer({ kind: "reject", problem });
    const model = yield* Fiber.join(making);
    yield* server.answer({ kind: "reject", problem });
    yield* settle;
    // oxlint-disable-next-line vitest/no-standalone-expect -- each test yields this setup.
    expect(Document.status(registry.get(model.model))).toBe("not-opened");
    return { server, registry, document: model };
  });

  it.effect("opens a file that could not be read once the server answers", () =>
    Effect.gen(function* () {
      const problem = Problems.InternalProblem.make();
      const { server, registry, document: model } = yield* unopened(problem);
      yield* TestClock.adjust("5 seconds");
      yield* server.received(({ operation }) => operation === "document.read");
      expect(Document.status(registry.get(model.model))).toBe("not-opened");
      yield* server.answer({ kind: "accept", body: disk() });
      yield* until(registry, model, "saved");
    }),
  );

  it.effect("reads a file the server refused again only when the author asks", () =>
    Effect.gen(function* () {
      const problem = Problems.ForbiddenProblem.make();
      const { server, registry, document: model } = yield* unopened(problem);
      yield* TestClock.adjust("10 seconds");
      expect(yield* nextRequest(server)).toBeUndefined();
      model.retry();
      yield* until(registry, model, "loading");
      yield* server.answer({ kind: "accept", body: disk() });
      yield* until(registry, model, "saved");
    }),
  );

  it.effect("reads a changed file again after a read of it failed", () =>
    Effect.gen(function* () {
      const { server, registry, document: model } = yield* open;
      yield* announce(server, "sha256:2");
      yield* server.answer({ kind: "reject", problem: Problems.InternalProblem.make() });
      yield* until(registry, model, "stale");
      model.retry();
      const reread = yield* server.answer({
        kind: "accept",
        body: disk({ revision: "sha256:2", content: "<h1>Costs</h1>" }),
      });
      expect(reread.operation).toBe("document.read");
      expect(yield* until(registry, model, "external")).toMatchObject({
        draft: "<h1>Costs</h1>",
      });
    }),
  );
});

/**
 * The author, another writer on disk, and the gateway, each as one actor.
 * The author edits, undoes to the text first read, saves, takes the version
 * on disk, or writes over it, and time passes for the save that follows an
 * edit. The other writer changes, restores, or deletes the file. The gateway
 * answers the request that waited longest from the file as it is, or does
 * the work and loses the answer, and reports each new revision on the
 * workspace stream. A revision names its text, as the gateway's etags do.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Edit", {}),
  Schema.TaggedStruct("Undo", {}),
  Schema.TaggedStruct("Save", {}),
  Schema.TaggedStruct("Wait", {}),
  Schema.TaggedStruct("TakeSaved", {}),
  Schema.TaggedStruct("Overwrite", {}),
  Schema.TaggedStruct("Change", {}),
  Schema.TaggedStruct("Restore", {}),
  Schema.TaggedStruct("Delete", {}),
  Schema.TaggedStruct("Respond", {}),
  Schema.TaggedStruct("Lose", {}),
]);
type Command = typeof Command.Type;

/** Let every fiber the last step woke run until it waits again. */
const settle = Effect.promise(
  () =>
    new Promise<void>((resolve) => {
      setImmediate(resolve);
    }),
).pipe(Effect.repeat({ times: 50 }));

const decodeWrite = Schema.decodeUnknownSync(Api.WriteDocumentRequest);

/** Run `commands`, then let the author take the way out of a conflict. Returns whether every check held. */
const model = (commands: ReadonlyArray<Command>) =>
  Effect.gen(function* () {
    const { server, registry, document: handle } = yield* open;
    const initial = disk();
    let file: Document.Version | null = { revision: initial.revision, content: initial.content };
    // Revisions as the wire carries them, by the text they name.
    const revisions = new Map<string, string>([[initial.content, initial.revision]]);
    let cursor = 2;
    // Every text the author typed. Studio writes no other text.
    const typed = new Set<string>();
    let held = true;
    const current = () => registry.get(handle.model);
    const announce = (revision: string | null) =>
      server.send({
        event: "document",
        id: `c-${(cursor += 1)}`,
        data: { document: document({ id: "report/index.html", path: "index.html", revision }) },
      });
    const replace = (content: string | null) => {
      if (content !== null && !revisions.has(content)) {
        revisions.set(content, `sha256:${revisions.size}`);
      }
      file = content === null ? null : disk({ revision: revisions.get(content), content });
      return file;
    };
    const write = (request: Server.Request, lose: boolean) =>
      Effect.gen(function* () {
        const { content } = decodeWrite(request.payload);
        if (!typed.has(content)) {
          held = false;
        }
        if (file === null || request.ifMatch !== file.revision) {
          yield* server.answer(
            lose
              ? { kind: "drop", body: document() }
              : {
                  kind: "reject",
                  problem: Api.SourceConflictProblem.make({
                    document: file === null ? null : disk(file),
                  }),
                },
          );
          return;
        }
        const written = replace(content);
        yield* server.answer({
          kind: lose ? "drop" : "accept",
          body: document({ revision: written?.revision }),
        });
        yield* announce(written?.revision ?? null);
      });
    /** Answer the request that waited longest, or do its work and lose the answer. */
    const respond = (lose: boolean) =>
      Effect.gen(function* () {
        const [request] = yield* server.waiting;
        if (request === undefined) {
          return;
        }
        if (request.operation === "document.read") {
          yield* server.answer(
            file === null
              ? { kind: "reject", problem: Problems.NotFoundProblem.make() }
              : { kind: lose ? "drop" : "accept", body: disk(file) },
          );
          return;
        }
        yield* write(request, lose);
      });
    const step = (command: Command, index: number): Effect.Effect<void> =>
      Effect.gen(function* () {
        switch (command._tag) {
          case "Edit": {
            const draft = `<h1>Draft ${index}</h1>`;
            typed.add(draft);
            return handle.edit(draft);
          }
          case "Undo":
            typed.add(initial.content);
            return handle.edit(initial.content);
          case "Save":
            return handle.save();
          case "Wait":
            return yield* TestClock.adjust("350 millis");
          case "TakeSaved":
            return handle.takeSaved();
          case "Overwrite": {
            const version = conflictOf(current());
            if (version) {
              handle.overwrite(version.revision);
            }
            return;
          }
          case "Change":
            return yield* announce(replace(`<h1>Disk ${index}</h1>`)?.revision ?? null);
          case "Restore":
            return yield* announce(replace(initial.content)?.revision ?? null);
          case "Delete":
            return yield* announce(replace(null)?.revision ?? null);
          case "Respond":
            return yield* respond(false);
          case "Lose":
            return yield* respond(true);
        }
      });
    for (const [index, command] of commands.entries()) {
      const before = current();
      yield* step(command, index);
      yield* settle;
      const after = current();
      // A draft with unsaved edits changes only when the author edits it or
      // takes the version on disk.
      if (
        Document.dirty(before) &&
        command._tag !== "Edit" &&
        command._tag !== "Undo" &&
        command._tag !== "TakeSaved" &&
        (after._tag !== "Open" || before._tag !== "Open" || after.draft !== before.draft)
      ) {
        return false;
      }
      if (!held) {
        return false;
      }
    }
    // Quiet: answer every request and let the pending save go out.
    for (let pass = 0; pass < 4; pass += 1) {
      yield* TestClock.adjust("350 millis");
      yield* settle;
      while ((yield* server.waiting).length > 0) {
        yield* respond(false);
        yield* settle;
      }
    }
    const quiet = current();
    // Unsaved edits that nothing holds back are on their way to disk.
    if (
      quiet._tag === "Open" &&
      quiet.phase._tag === "Idle" &&
      quiet.access === "edit" &&
      quiet.error === null &&
      Document.dirty(quiet)
    ) {
      return false;
    }
    // A document that says it is saved shows the text on disk.
    const shown = Document.status(quiet);
    if (
      (shown === "saved" || shown === "external") &&
      (quiet._tag !== "Open" ||
        file?.content !== quiet.draft ||
        file.revision !== quiet.saved?.revision)
    ) {
      return false;
    }
    // A conflict always has a way out: the author can drop the draft.
    if (Document.status(current()) === "conflict") {
      handle.takeSaved();
      yield* settle;
      if (Document.status(current()) === "conflict") {
        return false;
      }
    }
    return held;
  });

layer(Server.workspaceLayer, { buildPerTest: true })("document model", (it) => {
  it.effect.prop(
    "keeps the author's edits until the author lets go of them, and every conflict has a way out",
    [Arbitrary.array(Arbitrary.schema(Command), { maxLength: 12 })],
    ([commands]) => model(commands),
    { arbitrary: { runs: 60 } },
  );
});
