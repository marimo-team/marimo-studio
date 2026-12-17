import { describe, layer } from "@effect/vitest";
import * as StreamContract from "@marimo-studio/notebook/testing/Stream";
import * as View from "@marimo-studio/protocol/View";
import * as Api from "@marimo-studio/protocol/Workspace";
import * as Problems from "@marimo-team/host-protocol/Problems";
import * as S from "@marimo-team/host-protocol/Schemas";
import { Effect, Exit, Fiber, Layer, Schema } from "effect";
import { AtomRegistry } from "effect/reactivity";
import { expect } from "vite-plus/test";

import * as State from "../src/State.ts";
import * as Workspace from "../src/Workspace.ts";
import { content, read, snapshot, view, workspace } from "./fixtures.ts";
import * as Server from "./Server.ts";

StreamContract.contract("the workspace stream", {
  layer: Workspace.layer.pipe(Layer.provideMerge(Server.layer)),
  state: Effect.map(Workspace.Service, (workspace) => workspace.state),
  fixture: {
    snapshot: (cursor, names) =>
      snapshot({ cursor, views: names.map((name) => view({ name, default: false })) }),
    added: (id, name) => ({ event: "view", id, data: { view: view({ name, default: false }) } }),
    names: (state: State.State) => State.views(state).map(({ name }) => name),
  },
});

/** The workspace's state once the snapshot of `views` has arrived. */
const connected = (views = [view()]) =>
  Effect.gen(function* () {
    const server = yield* Server.Service;
    const workspace = yield* Workspace.Service;
    const registry = yield* AtomRegistry.AtomRegistry;
    yield* server.connected;
    yield* server.send(...snapshot({ views }));
    const result = yield* AtomRegistry.getResult(registry, workspace.state);
    return result;
  });

layer(Server.workspaceLayer, { buildPerTest: true })((it) => {
  describe("commands", () => {
    it.effect("a view update carries the view's etag and answers with the view as it now is", () =>
      Effect.gen(function* () {
        const server = yield* Server.Service;
        const workspace = yield* Workspace.Service;
        const state = yield* connected();
        const report = state.views.get("report");
        if (report === undefined) {
          throw new Error("The snapshot lists report");
        }
        const update = yield* Effect.forkChild(
          workspace.updateView({ view: report, request: { default: true } }),
        );
        const request = yield* server.answer({ kind: "accept", body: view({ etag: "b52c" }) });
        expect(request).toMatchObject({
          operation: "view.update",
          params: { view: "report" },
          ifMatch: "a41b7c",
          payload: { default: true },
        });
        expect((yield* Fiber.join(update)).etag).toBe("b52c");
      }),
    );

    it.effect("a stale view etag fails with the view as it now is", () =>
      Effect.gen(function* () {
        const server = yield* Server.Service;
        const workspace = yield* Workspace.Service;
        const report = (yield* connected()).views.get("report");
        if (report === undefined) {
          throw new Error("The snapshot lists report");
        }
        const rename = yield* Effect.forkChild(
          Effect.flip(
            workspace.updateView({
              view: report,
              request: { name: View.ViewName.make("summary") },
            }),
          ),
        );
        const problem = read(Api.ViewChangedProblem, "problems/view-generation-conflict.json");
        yield* server.answer({ kind: "reject", problem });
        const error = yield* Fiber.join(rename);
        expect(error).toBeInstanceOf(Api.ViewChangedProblem);
        expect(Schema.is(Api.ViewChangedProblem)(error) && error.view?.etag).toBe(
          problem.view?.etag,
        );
      }),
    );

    it.effect("retries a request whose answer was lost with the same key", () =>
      Effect.gen(function* () {
        const server = yield* Server.Service;
        const workspace = yield* Workspace.Service;
        const state = yield* connected();
        const etag = state.workspace?.etag;
        if (etag === undefined) {
          throw new Error("The snapshot names the workspace");
        }
        const create = () =>
          workspace.createView({
            etag,
            request: {
              name: View.ViewName.make("draft"),
              starter: Api.StarterId.make("vanilla:default"),
            },
          });
        const first = yield* Effect.forkChild(Effect.exit(create()));
        const lost = yield* server.answer({ kind: "drop", body: view({ name: "draft" }) });
        expect(Exit.isFailure(yield* Fiber.join(first))).toBe(true);
        const second = yield* Effect.forkChild(create());
        const retried = yield* server.answer({ kind: "accept", body: view({ name: "draft" }) });
        expect((yield* Fiber.join(second)).name).toBe("draft");
        expect(retried.idempotencyKey).toBe(lost.idempotencyKey);
        expect(retried.ifMatch).toBe(etag);
      }),
    );

    it.effect("sends a request again after a rejection with a new key", () =>
      Effect.gen(function* () {
        const server = yield* Server.Service;
        const workspace = yield* Workspace.Service;
        const report = (yield* connected([
          view(),
          view({ name: "draft", default: false }),
        ])).views.get("draft");
        if (report === undefined) {
          throw new Error("The snapshot lists draft");
        }
        const first = yield* Effect.forkChild(Effect.flip(workspace.deleteView(report)));
        const rejected = yield* server.answer({
          kind: "reject",
          problem: Problems.ConflictProblem.make({ detail: "A view is being sent" }),
        });
        expect(yield* Fiber.join(first)).toBeInstanceOf(Problems.ConflictProblem);
        const second = yield* Effect.forkChild(workspace.deleteView(report));
        const accepted = yield* server.answer({ kind: "accept" });
        yield* Fiber.join(second);
        expect(accepted.idempotencyKey).not.toBe(rejected.idempotencyKey);
      }),
    );

    it.effect("a stale document revision fails with the document as it now is", () =>
      Effect.gen(function* () {
        const server = yield* Server.Service;
        const workspace = yield* Workspace.Service;
        yield* connected();
        const write = yield* Effect.forkChild(
          Effect.flip(
            workspace.writeDocument({
              document: new Workspace.Address({
                view: View.ViewName.make("report"),
                path: Api.DocumentPath.make("index.html"),
              }),
              revision: S.Etag.make("sha256:e3b0c442"),
              content: "<h1>Sales</h1>",
              retry: false,
            }),
          ),
        );
        const problem = read(Api.SourceConflictProblem, "problems/source-conflict.json");
        const request = yield* server.answer({ kind: "reject", problem });
        expect(request).toMatchObject({
          operation: "document.write",
          params: { view: "report", path: "index.html" },
          ifMatch: "sha256:e3b0c442",
          payload: { content: "<h1>Sales</h1>" },
        });
        const error = yield* Fiber.join(write);
        expect(Schema.is(Api.SourceConflictProblem)(error) && error.document?.content).toBe(
          problem.document?.content,
        );
      }),
    );

    it.effect("each launch of a view draws a new key", () =>
      Effect.gen(function* () {
        const server = yield* Server.Service;
        const workspace = yield* Workspace.Service;
        const report = (yield* connected()).views.get("report");
        if (report === undefined) {
          throw new Error("The snapshot lists report");
        }
        const keys: Array<string | null> = [];
        for (const _ of [1, 2]) {
          const launch = yield* Effect.forkChild(workspace.launchView(report));
          keys.push(
            (yield* server.answer({
              kind: "accept",
              body: read(Api.ViewLaunch, "view-launch.json"),
            })).idempotencyKey,
          );
          expect((yield* Fiber.join(launch)).view).toBe("report");
        }
        expect(new Set(keys).size).toBe(2);
      }),
    );

    it.effect("reads a document's text at its revision", () =>
      Effect.gen(function* () {
        const server = yield* Server.Service;
        const workspace = yield* Workspace.Service;
        yield* connected();
        const read = yield* Effect.forkChild(
          workspace.readDocument(
            new Workspace.Address({
              view: View.ViewName.make("report"),
              path: Api.DocumentPath.make("src/app.js"),
            }),
          ),
        );
        const request = yield* server.answer({
          kind: "accept",
          body: content({ path: "src/app.js", content: "export {}" }),
        });
        expect(request.params).toEqual({ view: "report", path: "src/app.js" });
        expect((yield* Fiber.join(read)).content).toBe("export {}");
      }),
    );
  });

  it.effect("the workspace is a notebook without views until the first view is created", () =>
    Effect.gen(function* () {
      const result = yield* connected([]);
      expect(State.shown(result, null)).toBeNull();
      expect(result.workspace).toEqual(workspace());
    }),
  );
});
