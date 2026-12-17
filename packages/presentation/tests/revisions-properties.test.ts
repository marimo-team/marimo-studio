import { it } from "@effect/vitest";
import * as Client from "@marimo-studio/notebook/Client";
import * as View from "@marimo-studio/protocol/View";
import { Cause, Effect, Schema } from "effect";
import { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";
import { expect } from "vite-plus/test";

import * as Revisions from "../src/Revisions.ts";
import * as ViewStream from "../src/ViewStream.ts";
import { view } from "./view-server.ts";

const LOADED = "sha256:1";
const decodeView = Schema.decodeUnknownSync(Schema.Struct({ view: View.View }));

/** What the page's view stream shows next, as its atom publishes it. */
const Publish = Schema.Union([
  Schema.TaggedStruct("View", {
    revision: Schema.NullOr(Schema.Literals([LOADED, "sha256:2", "sha256:3"])),
  }),
  Schema.TaggedStruct("Removed", {}),
  Schema.TaggedStruct("Waiting", {}),
  Schema.TaggedStruct("Failed", {}),
]);
type Publish = typeof Publish.Type;

const resultOf = (
  publish: Publish,
  previous: AsyncResult.AsyncResult<ViewStream.State, ViewStream.StreamError>,
): AsyncResult.AsyncResult<ViewStream.State, ViewStream.StreamError> => {
  switch (publish._tag) {
    case "View":
      return AsyncResult.success({
        view: decodeView(JSON.parse(view(publish.revision))).view,
        renders: new Map(),
      });
    case "Removed":
      return AsyncResult.success({ view: null, renders: new Map() });
    case "Waiting":
      return AsyncResult.waiting(previous);
    case "Failed":
      return AsyncResult.failure(
        Cause.fail(Client.ClientError.make({ reason: "closed", message: "disconnected" })),
      );
  }
};

const settle = Effect.repeat(Effect.yieldNow, { times: 4 });

it.effect.prop(
  "a page reloads once, after its view publishes a revision other than the one it loaded",
  [Schema.Array(Publish).check(Schema.isMaxLength(8))],
  ([publishes]) =>
    Effect.gen(function* () {
      const registry = AtomRegistry.make();
      const records = Atom.make<AsyncResult.AsyncResult<ViewStream.State, ViewStream.StreamError>>(
        AsyncResult.initial(true),
      );
      let reloads = 0;
      yield* Effect.forkScoped(
        Revisions.follow({ loaded: LOADED, reload: () => (reloads += 1) }).pipe(
          Effect.provideService(ViewStream.Service, { acquire: Effect.succeed(records) }),
          Effect.provideService(AtomRegistry.AtomRegistry, registry),
        ),
      );
      yield* settle;
      let changed = false;
      for (const publish of publishes) {
        registry.set(records, resultOf(publish, registry.get(records)));
        yield* settle;
        changed ||=
          publish._tag === "View" && publish.revision !== null && publish.revision !== LOADED;
        expect(reloads, "reloads-once-after-a-new-revision").toBe(changed ? 1 : 0);
      }
    }).pipe(Effect.scoped),
);
