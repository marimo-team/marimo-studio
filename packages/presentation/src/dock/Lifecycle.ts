/**
 * Which Lens the page docks, as pure data.
 *
 * A Lens is a widget model whose synced state announces it. `transition` folds
 * the notebook's runtime and its widget stream into the Lenses that are open,
 * and `docked` names the one the page shows. The gateway's `_host/lens.py`
 * recognizes the same states to let their models reach the page.
 *
 * The page docks the oldest open Lens of the runtime it follows. The widget
 * stream drops its state on a `reset` and reads it again, so the open Lenses
 * stand until that read replaces them, and a reconnection leaves the dock in
 * place.
 *
 * @module
 */
import type * as Widgets from "@marimo-studio/notebook/Widgets";

import { Data, Schema } from "effect";

export interface State {
  /** The ready runtime of a notebook whose widgets the page may drive, or null. */
  readonly runtimeId: string | null;
  /** The runtime the widget stream last read, and its open Lenses, oldest first. */
  readonly open: { readonly runtimeId: string; readonly models: ReadonlyArray<string> } | null;
}

export type Message = Data.TaggedEnum<{
  Runtime: { readonly runtimeId: string | null };
  Widgets: { readonly event: Widgets.Event };
}>;
export const Message = Data.taggedEnum<Message>();

export const initial: State = { runtimeId: null, open: null };

const lifecycle = <M extends Schema.Top>(message: M) =>
  Schema.Struct({ op: Schema.Literal("model-lifecycle"), model_id: Schema.String, message });

/** Lens 0.3 names the schema of its display. Lens 0.2 has the `_lens_id` its browser views share. */
const LensState = Schema.Union([
  Schema.Struct({ _display: Schema.Struct({ schema: Schema.Literal("marimo-lens.display/1") }) }),
  Schema.Struct({ _lens_id: Schema.String }),
]);
const opensLens = Schema.is(
  lifecycle(Schema.Struct({ method: Schema.Literal("open"), state: LensState })),
);
const closes = Schema.is(lifecycle(Schema.Struct({ method: Schema.Literal("close") })));

/** The open Lenses after `event`, which reports on the widgets of one runtime. */
const follow = (open: State["open"], event: Widgets.Event): State["open"] => {
  switch (event._tag) {
    case "Synced":
      return {
        runtimeId: event.state.runtime_id,
        models: event.state.models.filter(opensLens).map((body) => body.model_id),
      };
    case "Message": {
      const { message, runtimeId } = event;
      if (open?.runtimeId !== runtimeId) {
        return open;
      }
      if (opensLens(message) && !open.models.includes(message.model_id)) {
        return { runtimeId, models: [...open.models, message.model_id] };
      }
      return closes(message) && open.models.includes(message.model_id)
        ? { runtimeId, models: open.models.filter((id) => id !== message.model_id) }
        : open;
    }
    default:
      return open;
  }
};

export const transition = (state: State, message: Message): State =>
  message._tag === "Runtime"
    ? { ...state, runtimeId: message.runtimeId }
    : { ...state, open: follow(state.open, message.event) };

/** The model of the Lens the page docks, or null for none. */
export const docked = ({ runtimeId, open }: State): string | null =>
  (runtimeId !== null && open?.runtimeId === runtimeId ? open.models[0] : undefined) ?? null;
