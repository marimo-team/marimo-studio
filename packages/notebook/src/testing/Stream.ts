import type { Scope } from "effect";

/**
 * The behavior `Client.follow` gives every stream it follows, as a test suite.
 *
 * A stream's test file supplies a layer that builds its follower together
 * with an `Upstream`, a server the suite scripts, the Effect that reads the
 * follower's state atom, and a `Fixture` that writes the stream's events.
 * The suite provides the layer with an `AtomRegistry`, `SecureRandom`, and
 * `TestClock`, built for each case.
 *
 * ```ts
 * contract("the workspace stream", {
 *   layer: Workspace.layer.pipe(Layer.provideMerge(server)),
 *   state: Effect.map(Workspace.Service, (workspace) => workspace.state),
 *   fixture,
 * });
 * ```
 *
 * @module
 */
import * as Vitest from "@effect/vitest";
import { Context, Effect, Layer, Option, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";
import { TestClock } from "effect/testing";
import { expect } from "vite-plus/test";

/** An event as a server or host writes it, with `data` as decoded JSON. */
export interface WireEvent {
  readonly event: string;
  readonly id?: string | undefined;
  readonly data: unknown;
}

export interface UpstreamInterface {
  /** The next stream the client opens, with the cursor it resumes from. */
  readonly connected: Effect.Effect<string | null>;
  /** Write events to the newest stream. */
  readonly send: (...events: ReadonlyArray<WireEvent>) => Effect.Effect<void>;
  /** End the newest stream. */
  readonly drop: Effect.Effect<void>;
  /** Answer the next stream the client opens with a `forbidden` problem. */
  readonly refuse: Effect.Effect<void>;
}

export class Upstream extends Context.Service<Upstream, UpstreamInterface>()(
  "@marimo-studio/notebook/testing/Stream/Upstream",
) {}

/** How one stream writes the records the suite names. */
export interface Fixture<S> {
  /** A snapshot with one record per name, ending in `ready` with `cursor`. */
  readonly snapshot: (cursor: string, names: ReadonlyArray<string>) => ReadonlyArray<WireEvent>;
  /** A live event with cursor `id` that adds the record `name`. */
  readonly added: (id: string, name: string) => WireEvent;
  /** The names of the records `state` holds, in order. */
  readonly names: (state: S) => ReadonlyArray<string>;
}

/** Run the stream contract against the follower that `layer` builds. */
export const contract = <S, R>(
  name: string,
  options: {
    readonly layer: Layer.Layer<
      R | Upstream,
      never,
      AtomRegistry.AtomRegistry | SecureRandom.SecureRandom
    >;
    readonly state: Effect.Effect<Atom.Atom<AsyncResult.AsyncResult<S, unknown>>, never, R>;
    readonly fixture: Fixture<S>;
  },
) =>
  Vitest.layer(
    Layer.provideMerge(options.layer, Layer.merge(AtomRegistry.layer, SecureRandom.layerWebCrypto)),
    { buildPerTest: true },
  )(name, (it) => {
    const { fixture } = options;
    type Requirements = R | Upstream | AtomRegistry.AtomRegistry | Scope.Scope;
    const test = <E>(title: string, body: Effect.Effect<void, E, Requirements>) =>
      it.effect(title, () => body);

    /** Wait until the state atom holds a result that satisfies `predicate`. */
    const until = (predicate: (result: AsyncResult.AsyncResult<S, unknown>) => boolean) =>
      Effect.gen(function* () {
        const state = yield* options.state;
        return yield* Atom.toStream(state).pipe(
          Stream.filter(predicate),
          Stream.runHead,
          Effect.flatMap(Effect.fromOption),
        );
      });
    const names = (result: AsyncResult.AsyncResult<S, unknown>) =>
      Option.match(AsyncResult.value(result), { onNone: () => null, onSome: fixture.names });
    const holding = (expected: ReadonlyArray<string>) =>
      until(
        (result) =>
          AsyncResult.isSuccess(result) &&
          names(result)?.join("\u0000") === expected.join("\u0000"),
      );
    const reconnecting = until((result) => result.waiting && !AsyncResult.isInitial(result));

    test(
      "publishes the snapshot at ready and not before",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const state = yield* options.state;
        const registry = yield* AtomRegistry.AtomRegistry;
        expect(yield* upstream.connected).toBeNull();
        const events = fixture.snapshot("c-1", ["intro"]);
        yield* upstream.send(...events.slice(0, -1));
        expect(AsyncResult.isSuccess(registry.get(state))).toBe(false);
        yield* upstream.send(...events.slice(-1));
        yield* holding(["intro"]);
      }),
    );

    test(
      "ignores an event it does not know and keeps its cursor",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        yield* upstream.connected;
        yield* upstream.send(
          ...fixture.snapshot("c-1", ["intro"]),
          { event: "comment", id: "c-2", data: { text: "later protocol" } },
          fixture.added("c-3", "chart"),
        );
        yield* holding(["chart", "intro"]);
        yield* upstream.drop;
        yield* reconnecting;
        yield* TestClock.adjust("250 millis");
        expect(yield* upstream.connected).toBe("c-3");
      }),
    );

    test(
      "keeps its state while it reconnects and resumes from the last cursor",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        yield* upstream.connected;
        yield* upstream.send(...fixture.snapshot("c-7", ["intro"]));
        yield* holding(["intro"]);
        yield* upstream.drop;
        const waiting = yield* reconnecting;
        expect(names(waiting)).toEqual(["intro"]);
        yield* TestClock.adjust("250 millis");
        expect(yield* upstream.connected).toBe("c-7");
        yield* upstream.send(fixture.added("c-8", "chart"), {
          event: "ready",
          id: "c-8",
          data: {},
        });
        yield* holding(["chart", "intro"]);
      }),
    );

    test(
      "doubles its backoff while connections fail before ready",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        yield* upstream.connected;
        yield* upstream.send(...fixture.snapshot("c-1", ["intro"]));
        yield* holding(["intro"]);
        yield* upstream.drop;
        yield* TestClock.adjust("250 millis");
        expect(yield* upstream.connected).toBe("c-1");
        yield* upstream.drop;
        yield* TestClock.adjust("500 millis");
        expect(yield* upstream.connected).toBe("c-1");
      }),
    );

    test(
      "reconnects when the stream sends nothing for 45 seconds",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        yield* upstream.connected;
        yield* upstream.send(...fixture.snapshot("c-3", ["intro"]));
        yield* holding(["intro"]);
        yield* TestClock.adjust("45 seconds");
        yield* reconnecting;
        yield* TestClock.adjust("250 millis");
        expect(yield* upstream.connected).toBe("c-3");
      }),
    );

    test(
      "rebuilds its state from the snapshot after reset",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        yield* upstream.connected;
        yield* upstream.send(...fixture.snapshot("c-1", ["intro"]));
        yield* holding(["intro"]);
        yield* upstream.send({ event: "reset", data: {} }, ...fixture.snapshot("d-1", ["chart"]));
        yield* holding(["chart"]);
        yield* upstream.drop;
        yield* reconnecting;
        yield* TestClock.adjust("250 millis");
        expect(yield* upstream.connected).toBe("d-1");
      }),
    );

    test(
      "keeps its state while the snapshot after reset arrives",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        const state = yield* options.state;
        const registry = yield* AtomRegistry.AtomRegistry;
        yield* upstream.connected;
        yield* upstream.send(...fixture.snapshot("c-1", ["intro"]));
        yield* holding(["intro"]);
        const fresh = fixture.snapshot("d-1", ["chart"]);
        yield* upstream.send({ event: "reset", data: {} }, ...fresh.slice(0, -1));
        yield* reconnecting;
        expect(names(registry.get(state))).toEqual(["intro"]);
        yield* upstream.send(...fresh.slice(-1));
        yield* holding(["chart"]);
      }),
    );

    test(
      "stops with its last state when the server refuses the stream",
      Effect.gen(function* () {
        const upstream = yield* Upstream;
        yield* upstream.connected;
        yield* upstream.send(...fixture.snapshot("c-1", ["intro"]));
        yield* holding(["intro"]);
        yield* upstream.refuse;
        yield* upstream.drop;
        yield* TestClock.adjust("250 millis");
        const stopped = yield* until((result) => AsyncResult.isFailure(result) && !result.waiting);
        expect(names(stopped)).toEqual(["intro"]);
      }),
    );
  });
