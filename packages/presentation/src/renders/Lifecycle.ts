/**
 * The lifecycle of one `<marimo-output render>` element, as pure data.
 *
 * The element follows its render's `Render` record. `transition` folds each
 * snapshot of the view's render records, and the outcome of each
 * presentation, into the host's state and returns the effects the host
 * performs: presenting a bundle, dropping one, showing regions, and firing
 * events. `phase`, `problems`, and `status` read what the element shows from the
 * state. None of them touches the DOM.
 *
 * The host keeps the last files on screen while new ones render. It presents
 * a new bundle off screen and swaps it in once its main file is ready, and a
 * record that returns to the files on screen drops the bundle on its way. A
 * failed render shows its diagnostics beside the files. `marimo-output-ready`
 * fires for the first files, `marimo-output-updated` for each later swap,
 * and `marimo-output-error` on each transition into `error`.
 *
 * @module
 */
import type * as Render from "@marimo-studio/protocol/Render";

import { Data } from "effect";

import type { RenderDiagnostic as Diagnostic, RenderErrorDetail, RenderRecord } from "../api.ts";
import type { Phase } from "../Readiness.ts";
import type { Snapshot } from "./Records.ts";

/** Files on screen, or on their way there. */
export interface Shown {
  readonly record: RenderRecord;
  readonly bundle: Render.RenderBundle;
}

export type Status = Data.TaggedEnum<{
  /** The view's render records have not arrived. */
  Connecting: {};
  /** The element follows its render's `record`. */
  Following: { readonly record: Render.Render };
  /** The element cannot show its render, for `diagnostics`, until the next records. */
  Unavailable: { readonly diagnostics: ReadonlyArray<Diagnostic> };
}>;
export const Status = Data.taggedEnum<Status>();

export interface State {
  /** The render the element shows, such as `main.typ`. */
  readonly source: string;
  readonly status: Status;
  /** The files on screen. */
  readonly shown: Shown | null;
  /** The id of the bundle on its way to the screen. */
  readonly showing: string | null;
}

export type Message = Data.TaggedEnum<{
  /** The element cannot show its render, for `diagnostics`. */
  Failed: { readonly diagnostics: ReadonlyArray<Diagnostic> };
  /** The view's render records changed. */
  Records: { readonly snapshot: Snapshot };
  /** The bundle on its way is on screen. */
  Presented: { readonly shown: Shown };
  /** The bundle `bundle` on its way could not be shown. */
  Unpresentable: { readonly bundle: string; readonly message: string };
}>;
export const Message = Data.taggedEnum<Message>();

export type Effect = Data.TaggedEnum<{
  /** Present `shown` off screen, in place of the bundle on its way. */
  Present: { readonly shown: Shown };
  /** Drop the bundle on its way. */
  Abort: {};
  /** Show the regions of the files on screen. */
  Regions: {};
  Dispatch: {
    readonly type: "marimo-output-ready" | "marimo-output-updated" | "marimo-output-error";
    readonly detail: RenderRecord | RenderErrorDetail;
  };
}>;
export const Effect = Data.taggedEnum<Effect>();

export interface Step {
  readonly state: State;
  readonly effects: ReadonlyArray<Effect>;
}

export const initial = (source: string): State => ({
  source,
  status: Status.Connecting(),
  shown: null,
  showing: null,
});

const problem = (code: string, message: string, hint = ""): Diagnostic => ({
  code,
  severity: "error",
  message,
  hint,
  source: null,
});

/** The page's record of a bundle, with file URLs resolved against `base`. */
const pageRecord = (source: string, bundle: Render.RenderBundle, base: URL): RenderRecord =>
  Object.freeze({
    render: source,
    bundle: bundle.id,
    main: bundle.main,
    preview: bundle.preview,
    files: Object.freeze(
      bundle.files.map((file) =>
        Object.freeze({
          path: file.path,
          mediaType: file.media_type,
          size: file.size,
          url: new URL(file.url, base).href,
        }),
      ),
    ),
    warnings: Object.freeze([...bundle.warnings]),
    absent: Object.freeze([...bundle.absent]),
    regions: Object.freeze([...bundle.regions]),
  });

/** Whether the files on screen are the bundle the record names. */
const current = (state: State, record: Render.Render): boolean =>
  state.shown !== null && state.shown.bundle.id === record.bundle?.id;

export function phase(state: State): Phase {
  const { status, shown } = state;
  switch (status._tag) {
    case "Connecting":
      return shown === null ? "connecting" : "updating";
    case "Unavailable":
      return "error";
    case "Following": {
      const { record } = status;
      if (record.state.status === "failed") {
        return "error";
      }
      if (record.state.status === "ready" && current(state, record)) {
        return "ready";
      }
      return shown === null ? "loading" : "updating";
    }
  }
}

/** The diagnostics the host lists: why it fails, or the warnings of the files on screen. */
export function problems(state: State): ReadonlyArray<Diagnostic> {
  const { status } = state;
  if (status._tag === "Unavailable") {
    return status.diagnostics;
  }
  if (status._tag === "Following" && status.record.state.status === "failed") {
    return status.record.state.diagnostics;
  }
  return state.shown?.bundle.warnings ?? [];
}

/** Why the element shows an error, while its phase is `error`. */
export const failure = (state: State): Diagnostic | null =>
  phase(state) === "error"
    ? (problems(state)[0] ?? problem("render-failed", "The render failed."))
    : null;

/** The element's status line. */
export function status(state: State): string {
  const { status, shown } = state;
  if (status._tag !== "Following" || phase(state) === "error") {
    return "";
  }
  if (phase(state) === "ready" && shown !== null) {
    const { absent } = shown.bundle;
    return absent.length > 0 ? `Showing the default for ${absent.join(", ")}.` : "";
  }
  return "Rendering…";
}

/** `next`, with the event of an error it enters. */
const settle = (state: State, next: State, effects: Array<Effect>): Step => {
  const entered = failure(next);
  if (entered !== null && phase(state) !== "error") {
    const detail: RenderErrorDetail = {
      render: next.source,
      code: entered.code,
      message: entered.message,
      hint: entered.hint,
      diagnostics: problems(next),
    };
    effects.push(Effect.Dispatch({ type: "marimo-output-error", detail }));
  }
  return { state: next, effects };
};

const records = (state: State, snapshot: Snapshot): Step => {
  if (!snapshot.ready) {
    return settle(state, { ...state, status: Status.Connecting() }, []);
  }
  const record = snapshot.renders.get(state.source);
  if (record === undefined) {
    const declared = [...snapshot.renders.keys()].join(", ") || "none";
    const diagnostics = [
      problem(
        "render-unknown",
        `This view renders no file named ${state.source}.`,
        `Show a file the view renders: ${declared}.`,
      ),
    ];
    return settle(state, { ...state, status: Status.Unavailable({ diagnostics }) }, []);
  }
  const effects: Array<Effect> = [];
  let showing = state.showing;
  const { bundle } = record;
  if (bundle !== null && bundle.id !== showing) {
    if (bundle.id === state.shown?.bundle.id) {
      // The record returned to the files on screen before a newer bundle
      // finished loading, so that bundle no longer belongs there.
      if (showing !== null) {
        effects.push(Effect.Abort());
      }
      showing = null;
    } else {
      const shown = { record: pageRecord(state.source, bundle, snapshot.base), bundle };
      effects.push(Effect.Present({ shown }));
      showing = bundle.id;
    }
  }
  return settle(state, { ...state, status: Status.Following({ record }), showing }, effects);
};

/** Fold one message into the host's state. */
export function transition(state: State, message: Message): Step {
  switch (message._tag) {
    case "Failed":
      return settle(
        state,
        { ...state, status: Status.Unavailable({ diagnostics: message.diagnostics }) },
        [],
      );
    case "Records":
      return records(state, message.snapshot);
    case "Presented": {
      const { shown } = message;
      if (state.showing !== shown.bundle.id) {
        return { state, effects: [] };
      }
      // Listeners of the event find the bundle's regions in place.
      const effects: Array<Effect> = [
        Effect.Regions(),
        Effect.Dispatch({
          type: state.shown === null ? "marimo-output-ready" : "marimo-output-updated",
          detail: shown.record,
        }),
      ];
      return settle(state, { ...state, shown, showing: null }, effects);
    }
    case "Unpresentable": {
      if (state.showing !== message.bundle) {
        return { state, effects: [] };
      }
      const diagnostics = [problem("render-file-unavailable", message.message, "Reload the page.")];
      return settle(
        state,
        { ...state, showing: null, status: Status.Unavailable({ diagnostics }) },
        [],
      );
    }
  }
}

/** The diagnostic of a source that names no project file. */
export const invalid = (source: string): Diagnostic =>
  problem(
    "render-element-invalid",
    `<marimo-output render="${source}"> names no project file.`,
    'Name the file the view renders, such as render="main.typ".',
  );

/** The diagnostic of a page whose notebook runs in the browser. */
export const resultsUnavailable = (source: string): Diagnostic =>
  problem(
    "render-results-unavailable",
    `This page runs the notebook in the browser, so Studio has no notebook results to render ${source} with.`,
    'Set runtime = "server" in [tool.marimo-studio] to render it from notebook results.',
  );
