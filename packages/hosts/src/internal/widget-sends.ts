import type { HttpClientRequest } from "effect/http";

import * as Widgets from "@marimo-studio/protocol/experimental/Widgets";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { valueKey } from "@marimo-team/marimo-export";
import { Deferred, Effect, Exit, Option, Schema } from "effect";
import { HttpServerResponse } from "effect/http";

type Response = HttpServerResponse.HttpServerResponse;
type Request = typeof Widgets.WidgetRequest.Type;

const decode = Schema.decodeUnknownOption(Schema.fromJsonString(Widgets.WidgetRequest));

const RETENTION = "5 minutes";

interface Receipt<E> {
  readonly fingerprint: string;
  readonly result: Deferred.Deferred<Response, E>;
}

export const widgetSender = Effect.fnUntraced(function* <E>(
  dispatch: (
    payload: Request,
    key: string,
    runtimeId: string | undefined,
  ) => Effect.Effect<Response, E>,
) {
  const owner = yield* Effect.scope;
  const receipts = new Map<string, Receipt<E>>();
  return (request: HttpClientRequest.HttpClientRequest, url: URL) =>
    Effect.uninterruptibleMask((restore) =>
      Effect.gen(function* () {
        if (owner.state._tag === "Closed") {
          return yield* Problems.NoRuntimeProblem.make({ detail: "The widget host has closed." });
        }
        const key = request.headers["idempotency-key"];
        const body = request.body;
        const payload =
          body._tag === "Uint8Array" ? decode(new TextDecoder().decode(body.body)) : Option.none();
        if (!key || Option.isNone(payload)) {
          return yield* Problems.InvalidRequestProblem.make({
            detail: !key ? "Idempotency-Key is required" : "The body must be a WidgetRequest",
          });
        }
        const ids = url.searchParams.getAll("runtime_id");
        if (ids.length > 1 || ids[0] === "") {
          return yield* Problems.InvalidRequestProblem.make({
            detail: "Supply one nonempty runtime_id.",
          });
        }
        const fingerprint = valueKey([ids[0] ?? null, payload.value]);
        const held = receipts.get(key);
        if (held !== undefined) {
          if (held.fingerprint !== fingerprint) {
            return yield* Problems.ConflictProblem.make({
              detail: "The Idempotency-Key was used for another request",
            });
          }
          return yield* restore(Deferred.await(held.result));
        }
        // A retry can join a send after its first caller has disconnected.
        // The transport owns dispatch and expires accepted receipts.
        const result = Deferred.makeUnsafe<Response, E>();
        receipts.set(key, { fingerprint, result });
        const forget = Effect.sync(() => receipts.delete(key));
        const send = Effect.suspend(() => dispatch(payload.value, key, ids[0])).pipe(
          Effect.onExit((exit) => {
            Deferred.doneUnsafe(result, exit);
            return Exit.isSuccess(exit) && exit.value.status === 202
              ? Effect.forkIn(Effect.delay(forget, RETENTION), owner).pipe(Effect.asVoid)
              : Effect.asVoid(forget);
          }),
        );
        yield* Effect.forkIn(send, owner, { startImmediately: true });
        return yield* restore(Deferred.await(result));
      }),
    ).pipe(Effect.map((response) => HttpServerResponse.toClientResponse(response, { request })));
});
