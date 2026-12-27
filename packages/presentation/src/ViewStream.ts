/**
 * The view stream a page follows, `_studio/events` below its view's root.
 *
 * The stream carries the view's own record and the `Render` record of each
 * render its revision declares. A page holds one connection to it, which the
 * revision follower and the render hosts share: it opens for the first of
 * them and closes when the last one leaves. The gateway renders the view's
 * renders while the stream is open.
 *
 * @module
 */
import type * as Render from "@marimo-studio/protocol/Render";
import type { Scope, Stream } from "effect";
import type { HttpClient } from "effect/http";
import type { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";

import * as Client from "@marimo-studio/notebook/Client";
import * as View from "@marimo-studio/protocol/View";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Context, Effect, Layer } from "effect";

/** What the stream says of the view now. */
export interface State {
  /** The view's record, or null before it arrives and once the view is removed. */
  readonly view: typeof View.View.Type | null;
  /** Each render's record, by its source, such as `main.typ`. */
  readonly renders: ReadonlyMap<string, Render.Render>;
}

const viewClient = Client.api(View.ViewEventsApi, Problems.Problem);
type Events = Effect.Success<typeof viewClient>["View"]["events"];

/** A failure that stops the records: one of opening or reading the stream, or a local one. */
export type StreamError =
  | Effect.Error<ReturnType<Events>>
  | Stream.Error<Effect.Success<ReturnType<Events>>>
  | Client.ClientError;

/** The stream's records, initial until its first `ready`. */
export type Records = Atom.Atom<AsyncResult.AsyncResult<State, StreamError>>;

export interface Interface {
  /** Hold the stream until the scope closes, and read its records. */
  readonly acquire: Effect.Effect<Records, never, Scope.Scope>;
}

export class Service extends Context.Service<Service, Interface>()(
  "@marimo-studio/presentation/ViewStream/Service",
) {}

const initial = (): State => ({ view: null, renders: new Map() });

const reduce = (state: State, event: View.ClientViewStreamEvent): State => {
  if ("_tag" in event) {
    return state;
  }
  switch (event.event) {
    case "view":
      return { ...state, view: event.data.view };
    case "view.removed":
      return { ...state, view: null };
    case "render":
      return {
        ...state,
        renders: new Map(state.renders).set(event.data.render.source, event.data.render),
      };
    default:
      return state;
  }
};

/** The view stream that the `HttpClient` reaches below the view's root. */
export const layer: Layer.Layer<Service, never, HttpClient.HttpClient | AtomRegistry.AtomRegistry> =
  Layer.effect(
    Service,
    Effect.gen(function* () {
      const client = yield* viewClient;
      const acquire = yield* Client.shared({
        initial,
        reduce,
        resume: (state) => state,
        value: (state) => state,
        open: (cursor) => client.View.events({ headers: cursor === undefined ? {} : { cursor } }),
      });
      return Service.of({ acquire });
    }),
  );
