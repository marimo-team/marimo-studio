/**
 * `Client.commands` sending commands through `Client.api` to a server the
 * test answers, with tear scheduling the fibers. A request stays open until
 * the test answers it, cuts it, or never does, so several callers overlap,
 * and time moves so retry windows run out.
 *
 * Run with `pnpm --filter @marimo-studio/notebook test:tear`.
 */
import type { Choice } from "@anomaly/tear/mbt";

import { effect, effectHost } from "@anomaly/tear/host/effect";
import { choice, expect, reply, response, test } from "@anomaly/tear/mbt";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Clock, Context, Effect, Layer, Schema } from "effect";
import { SecureRandom } from "effect/crypto";
import { HttpClient, HttpClientRequest } from "effect/http";
import { HttpApi, HttpApiEndpoint, HttpApiGroup } from "effect/http-api";

import * as Client from "../src/Client.ts";

const WINDOW_MS = 10_000;
const WAIT_MS = 4000;

/** `keyed` callers each hold one request identity. `mutation` callers each rerun one command. */
const keyed = ["a", "b"] as const;
const mutations = ["m0", "m1"] as const;
type Caller = (typeof keyed)[number] | (typeof mutations)[number];

/** One request the client sent: which caller, with which key, when. */
const Attempt = Schema.Struct({
  id: Schema.Number,
  caller: Schema.String,
  key: Schema.String,
  at: Schema.Number,
});
type Attempt = typeof Attempt.Type;
const Snap = Schema.Struct({ attempts: Schema.Array(Attempt) });
const decodeSnap = Schema.decodeUnknownSync(Snap);

/** One command: a caller's numbered attempt, keyed by `idempotency-key`. */
const RunApi = HttpApi.make("Run").add(
  HttpApiGroup.make("Run").add(
    HttpApiEndpoint.post("run", "/run/:caller/:attempt", {
      params: Schema.Struct({ caller: Schema.String, attempt: Schema.String }),
      headers: Schema.Struct({ key: Schema.String }).pipe(
        Schema.encodeKeys({ key: "idempotency-key" }),
      ),
      success: Schema.Struct({ ok: Schema.Boolean }),
    }),
  ),
);

/** `ok` and `rejected` settle a request. `unavailable` and `cut` leave its outcome unknown. */
const answers = ["ok", "rejected", "unavailable", "cut"] as const;
type Answer = (typeof answers)[number];

const problem = (status: number, title: string) => ({
  kind: "respond" as const,
  text: response(status, JSON.stringify({ type: `urn:test:${status}`, title, status }), {
    "content-type": "application/problem+json",
  }),
});

const parts = {
  ok: reply.json(200, { ok: true }),
  rejected: problem(409, "Conflict"),
  unavailable: problem(503, "Unavailable"),
  cut: reply.cut(),
};

/** How a caller sees a command end: a local reason, a rejection, or an unknown outcome. */
const outcome = (cause: unknown) => {
  if (Schema.is(Client.ClientError)(cause)) {
    return cause.reason;
  }
  return Client.isRejection(cause) ? "rejected" : "uncertain";
};

class Commands extends Context.Service<
  Commands,
  {
    readonly attempts: ReadonlyArray<Attempt>;
    readonly run: (caller: Caller) => Effect.Effect<string>;
  }
>()("@marimo-studio/notebook/tests/Client.system/Commands") {
  static readonly layer = (url: string) =>
    Layer.effect(
      Commands,
      Effect.gen(function* () {
        const commands = yield* Client.commands(`${WINDOW_MS} millis`);
        const client = yield* Client.api(RunApi, Problems.Problem).pipe(
          Effect.provideServiceEffect(
            HttpClient.HttpClient,
            Effect.map(
              HttpClient.HttpClient,
              HttpClient.mapRequestInput(HttpClientRequest.prependUrl(url)),
            ),
          ),
        );
        const attempts: Array<Attempt> = [];
        const send = (caller: Caller) => (key: string) =>
          Effect.gen(function* () {
            const id = attempts.length;
            attempts.push({ id, caller, key, at: yield* Clock.currentTimeMillis });
            yield* client.Run.run({
              params: { caller, attempt: String(id) },
              headers: { key },
            });
            return "ok";
          });
        const mutationOf = {
          m0: commands.mutation(send("m0")),
          m1: commands.mutation(send("m1")),
        };
        return {
          attempts,
          run: (caller: Caller) =>
            (caller === "m0" || caller === "m1"
              ? mutationOf[caller]
              : commands.keyed(caller, send(caller))
            ).pipe(Effect.catch((cause) => Effect.succeed(outcome(cause)))),
        };
      }),
    );
}

const client = effectHost({
  // `Client.commands` draws keys from `SecureRandom` over
  // `crypto.getRandomValues`, which a mixed host seeds per trial.
  runtime: effect({ patchBuiltins: true }),
  layer: (tear) =>
    Commands.layer(tear.urls["server"] ?? "").pipe(
      Layer.provide([tear.httpClient, SecureRandom.layerWebCrypto]),
      Layer.provideMerge(tear.runtime),
    ),
  act: (action: { readonly caller: Caller }) =>
    Effect.flatMap(Commands, (commands) => commands.run(action.caller)),
  observe: () => Effect.map(Commands, (commands) => ({ attempts: [...commands.attempts] })),
});

type Act =
  | { readonly client: { readonly caller: Caller } }
  | { readonly server: { readonly call: string; readonly answer: Answer } }
  | { readonly env: { readonly kind: "advance"; readonly by: { readonly ms: number } } };

/** What the test answered: an attempt, and how many attempts the client had sent then. */
interface State {
  answered: Array<{ attempt: number; answer: Answer; attemptsBefore: number }>;
}

const attemptOf = (path: string) => Number(path.split("/").at(-1));

export default test<Act, State, { client: typeof client }, ["server"]>({
  id: "notebook-client-commands",
  maxSteps: 20,
  allowPending: true,
  hosts: { client },
  services: ["server"],
  links: { client: ["server"] },
  state: () => ({ answered: [] }),
  choices(w): Array<Choice<Act>> {
    return [
      ...[...keyed, ...mutations].map((caller) => choice<Act>({ client: { caller } }, 2)),
      ...w.calls.flatMap((call) =>
        answers.map((answer) => choice<Act>({ server: { call: call.id, answer } })),
      ),
      choice<Act>({ env: { kind: "advance", by: { ms: WAIT_MS } } }),
    ];
  },
  act(w, action) {
    if ("env" in action) {
      w.env.advance(action.env.by.ms);
    } else if ("server" in action) {
      const call = w.calls.find((open) => open.id === action.server.call);
      if (call !== undefined) {
        w.state.answered.push({
          attempt: attemptOf(call.path),
          answer: action.server.answer,
          attemptsBefore: decodeSnap(w.snapshots.client).attempts.length,
        });
      }
      w.services.server.reply(action.server.call, parts[action.server.answer]);
    } else {
      w.hosts.client.send(action.client);
    }
  },
  check(w) {
    const { attempts } = decodeSnap(w.snapshots.client);
    for (const call of w.calls) {
      const attempt = attempts[attemptOf(call.path)];
      expect(call.headers["idempotency-key"], "request-carries-its-key").toEqual(attempt?.key);
    }
    const first = new Map<string, Attempt>();
    for (const attempt of attempts) {
      const owner = first.get(attempt.key) ?? attempt;
      first.set(attempt.key, owner);
      expect(attempt.caller, "key-belongs-to-one-caller").toEqual(owner.caller);
      expect(attempt.at - owner.at < WINDOW_MS, "key-reused-only-within-window").toEqual(true);
    }
    // A caller draws a new key only once the server settled the request that
    // held the previous one, or its retry window ran out.
    const settled = (key: string, before: number) =>
      w.state.answered.some(
        ({ attempt, answer, attemptsBefore }) =>
          attempts[attempt]?.key === key &&
          (answer === "ok" || answer === "rejected") &&
          attemptsBefore <= before,
      );
    for (const attempt of attempts) {
      const previous = attempts
        .slice(0, attempt.id)
        .findLast((earlier) => earlier.caller === attempt.caller);
      if (previous === undefined || previous.key === attempt.key) {
        continue;
      }
      const start = first.get(previous.key)?.at ?? previous.at;
      expect(
        {
          attempt: attempt.id,
          retired: settled(previous.key, attempt.id) || attempt.at - start >= WINDOW_MS,
        },
        "new-key-only-after-settled-or-expired",
      ).toEqual({ attempt: attempt.id, retired: true });
    }
    for (const caller of mutations) {
      const open = w.calls.filter((call) => attempts[attemptOf(call.path)]?.caller === caller);
      expect(open.length <= 1, "mutation-sends-one-request-at-a-time").toEqual(true);
    }
  },
});
