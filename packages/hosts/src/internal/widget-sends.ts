import type { HttpClientRequest } from "effect/http";

import * as Widgets from "@marimo-studio/protocol/experimental/Widgets";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { valueKey } from "@marimo-team/marimo-export";
import { Clock, Deferred, Effect, Exit, Option, Schema } from "effect";
import { HttpServerResponse } from "effect/http";

type Response = HttpServerResponse.HttpServerResponse;
type Request = typeof Widgets.WidgetRequest.Type;

const decode = Schema.decodeUnknownOption(Schema.fromJsonString(Widgets.WidgetRequest));

/** Accepted widget sends keep their response for five minutes after dispatch completes. */
const RECEIPTS = 300_000;

interface Receipt<E> {
  readonly fingerprint: string;
  readonly result: Deferred.Deferred<Response, E>;
  expires: number;
}

export function widgetSender<E>(
  dispatch: (payload: Request, key: string) => Effect.Effect<Response, E>,
) {
  const receipts = new Map<string, Receipt<E>>();
  return (request: HttpClientRequest.HttpClientRequest) =>
    Effect.uninterruptibleMask((restore) =>
      Effect.gen(function* () {
        const key = request.headers["idempotency-key"];
        const body = request.body;
        const payload =
          body._tag === "Uint8Array" ? decode(new TextDecoder().decode(body.body)) : Option.none();
        if (!key || Option.isNone(payload)) {
          return yield* Problems.InvalidRequestProblem.make({
            detail: !key ? "Idempotency-Key is required" : "The body must be a WidgetRequest",
          });
        }
        const fingerprint = valueKey(payload.value);
        const now = yield* Clock.currentTimeMillis;
        for (const [held, receipt] of receipts) {
          if (receipt.expires <= now) {
            receipts.delete(held);
          }
        }
        const held = receipts.get(key);
        if (held !== undefined) {
          if (held.fingerprint !== fingerprint) {
            return yield* Problems.ConflictProblem.make({
              detail: "The Idempotency-Key was used for another request",
            });
          }
          return yield* restore(Deferred.await(held.result));
        }
        const receipt = {
          fingerprint,
          result: Deferred.makeUnsafe<Response, E>(),
          expires: Infinity,
        };
        // A caller can leave after the runtime accepts its command but before it replies.
        receipts.set(key, receipt);
        const exit = yield* Effect.exit(Effect.suspend(() => dispatch(payload.value, key)));
        if (Exit.isSuccess(exit) && exit.value.status === 202) {
          receipt.expires = (yield* Clock.currentTimeMillis) + RECEIPTS;
        } else {
          receipts.delete(key);
        }
        Deferred.doneUnsafe(receipt.result, exit);
        return yield* exit;
      }),
    ).pipe(Effect.map((response) => HttpServerResponse.toClientResponse(response, { request })));
}
