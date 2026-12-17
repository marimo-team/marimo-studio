import type { HttpClient } from "effect/http";

import { Effect, Fiber, Stream } from "effect";
import { HttpBody } from "effect/http";
import { TestClock } from "effect/testing";
import { expect } from "vite-plus/test";

export const filtered = (http: HttpClient.HttpClient, notebook: string) =>
  Effect.gen(function* () {
    const response = yield* http.get(`/notebooks/${notebook}/events`, {
      urlParams: { kinds: "variable", run_id: "run-e1" },
    });
    const chunks = yield* response.stream.pipe(
      Stream.decodeText,
      Stream.takeUntil((chunk) => chunk.includes("event: ready")),
      Stream.runCollect,
    );
    expect(response.status).toBe(200);
    const body = chunks.join("");
    expect(body.match(/^event: .*/gm)).toEqual(["event: variable", "event: ready"]);
    expect(body).toContain('"name":"days"');
    return body;
  });

export const retries = <E>(
  http: HttpClient.HttpClient,
  notebook: string,
  dispatched: Effect.Effect<(accept: boolean) => Effect.Effect<void>, E>,
) =>
  Effect.gen(function* () {
    const post = (values: Record<string, number>, key?: string) =>
      http.post(`/notebooks/${notebook}/runtime/studio/widgets/send`, {
        headers: key === undefined ? {} : { "idempotency-key": key },
        body: HttpBody.jsonUnsafe({ kind: "set_values", values }),
      });
    const first = yield* Effect.forkChild(post({ slider: 1, check: 0 }, "one"));
    const reply = yield* dispatched;
    yield* TestClock.adjust("6 minutes");
    const second = yield* Effect.forkChild(post({ check: 0, slider: 1 }, "one"));
    const conflict = yield* post({ slider: 2 }, "one");
    expect(conflict.status).toBe(409);
    yield* reply(true);
    const original = yield* Fiber.join(first);
    const duplicate = yield* Fiber.join(second);
    const later = yield* post({ slider: 1, check: 0 }, "one");
    expect([original.status, duplicate.status, later.status]).toEqual([202, 202, 202]);
    const body = yield* original.json;
    expect(yield* duplicate.json).toEqual(body);
    expect(yield* later.json).toEqual(body);
    expect((yield* post({ slider: 1 })).status).toBe(400);
    yield* TestClock.adjust("5 minutes");
    const fresh = yield* Effect.forkChild(post({ slider: 2 }, "one"));
    yield* (yield* dispatched)(false);
    expect((yield* Fiber.join(fresh)).status).toBe(501);
    const retry = yield* Effect.forkChild(post({ slider: 3 }, "one"));
    yield* (yield* dispatched)(true);
    expect((yield* Fiber.join(retry)).status).toBe(202);
    return body;
  });
