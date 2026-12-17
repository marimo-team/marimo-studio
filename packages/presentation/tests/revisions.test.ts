import { assert, layer } from "@effect/vitest";
import { Effect } from "effect";
import { TestClock } from "effect/testing";

import * as Revisions from "../src/Revisions.ts";
import * as ViewServer from "./view-server.ts";

/** Follow the view's revisions from `sha256:1`, recording each reload in `reloads`. */
const follow = (reloads: Array<string>) =>
  Effect.forkScoped(Revisions.follow({ loaded: "sha256:1", reload: () => reloads.push("reload") }));

layer(ViewServer.layer, { buildPerTest: true })("the revision follower", (it) => {
  it.effect("reloads once when the view publishes a revision other than the page's", () =>
    Effect.gen(function* () {
      const server = yield* ViewServer.ViewServer;
      const reloads: Array<string> = [];
      yield* follow(reloads);
      assert.isNull(yield* server.connected);
      yield* server.send(
        `event: view\ndata: ${ViewServer.view("sha256:1")}\n\n`,
        "event: ready\nid: c-1\ndata: {}\n\n",
      );
      // A reconnect shows the first connection was read to its end.
      yield* server.drop;
      yield* TestClock.adjust("250 millis");
      assert.strictEqual(yield* server.connected, "c-1");
      assert.deepStrictEqual(reloads, []);

      yield* server.send(
        "event: ready\nid: c-1\ndata: {}\n\n",
        `event: view\nid: c-2\ndata: ${ViewServer.view("sha256:2")}\n\n`,
        `event: view\nid: c-3\ndata: ${ViewServer.view("sha256:3")}\n\n`,
      );
      yield* server.drop;
      yield* TestClock.adjust("250 millis");
      yield* server.connected;
      assert.deepStrictEqual(reloads, ["reload"]);
    }),
  );

  it.effect("keeps the page while the view has no publication", () =>
    Effect.gen(function* () {
      const server = yield* ViewServer.ViewServer;
      const reloads: Array<string> = [];
      yield* follow(reloads);
      yield* server.connected;
      yield* server.send(
        `event: view\ndata: ${ViewServer.view(null)}\n\n`,
        "event: ready\nid: c-1\ndata: {}\n\n",
      );
      yield* server.drop;
      yield* TestClock.adjust("250 millis");
      yield* server.connected;
      assert.deepStrictEqual(reloads, []);
    }),
  );
});
