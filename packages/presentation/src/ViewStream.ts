/**
 * The view stream a page follows, `_studio/events` below its view's root.
 *
 * The stream carries the view's own record and the `Render` record of each
 * render its revision declares. A page holds one connection to it, which the
 * revision follower and the render elements share: it opens for the first of
 * them and closes when the last one leaves. The gateway renders the view's
 * renders while the stream is open.
 *
 * @module
 */
import type * as Render from "@marimo-studio/protocol/Render";
import type { Scope } from "effect";
import type { HttpClient } from "effect/http";
import type { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";

import * as Client from "@marimo-studio/notebook/Client";
import * as View from "@marimo-studio/protocol/View";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { Context, Effect, Layer, Stream } from "effect";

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

/**
 * The recorded states the page shows, as `<source>:<state>`, which renders
 * read beside running notebooks. `changed` completes when the page shows
 * another one.
 */
export interface States {
  readonly current: Effect.Effect<ReadonlyArray<string>>;
  readonly changed: Effect.Effect<void>;
}

const none: States = { current: Effect.succeed([]), changed: Effect.never };

/**
 * The view stream that the `HttpClient` reaches below the view's root. It opens
 * again, with a fresh snapshot, when the page shows other `states`.
 */
export const layer = (
  states: States = none,
): Layer.Layer<Service, never, HttpClient.HttpClient | AtomRegistry.AtomRegistry> =>
  Layer.effect(
    Service,
    Effect.gen(function* () {
      const client = yield* viewClient;
      let shown: ReadonlyArray<string> = [];
      const acquire = yield* Client.shared({
        initial,
        reduce,
        resume: (state) => state,
        value: (state) => state,
        open: Effect.fnUntraced(function* (cursor, restart) {
          const state = yield* states.current;
          const moved = cursor !== undefined && state.join("\n") !== shown.join("\n");
          if (moved) {
            restart();
          }
          shown = state;
          const events = yield* client.View.events({
            headers: cursor === undefined || moved ? {} : { cursor },
            query: state.length === 0 ? {} : { state },
          });
          return Stream.interruptWhen(events, states.changed);
        }),
      });
      return Service.of({ acquire });
    }),
  );
