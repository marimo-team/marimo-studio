/**
 * Edit one source document of a view and keep it on disk.
 *
 * The workspace stream reports the file on disk. A matching write or reread
 * advances the base revision while preserving edits made during the request.
 * When the document leaves the workspace, a pending draft loses its base.
 * Reusing the path then requires a fresh comparison.
 *
 * `transition` decides whether a save can start. `make` serializes reads and
 * writes while the author can keep editing. Each edit starts a 350 ms delay.
 * A due save waits for a blocked write or conflict to clear. A read or write
 * that failed without the server's refusal runs again every 5 seconds until
 * the server answers. It first reads a file whose record has a new revision,
 * so a write whose answer was lost is found on disk.
 *
 * @module
 */
import * as Api from "@marimo-studio/protocol/Workspace";
import { Data, Effect, Option, Queue, Schema, Stream } from "effect";
import { Atom, AtomRegistry } from "effect/reactivity";

import type { Failure } from "./errors.ts";

import { failure } from "./errors.ts";
import * as State from "./State.ts";
import * as Workspace from "./Workspace.ts";

/** A version of the document as it was on disk. */
export interface Version {
  readonly revision: State.DocumentContent["revision"];
  readonly content: string;
}

/** One write of the draft: `content` over the version at `revision`. */
export interface Attempt {
  readonly revision: Version["revision"];
  readonly content: string;
}

/** Where the draft stands against the file on disk. */
export type Phase = Data.TaggedEnum<{
  /** No write is in flight. */
  Idle: {};
  /** `content` is being written over the version at `revision`. */
  Saving: { readonly revision: Version["revision"]; readonly content: string };
  /**
   * The version on disk differs from a draft with unsaved edits. `current`
   * is null when the file is gone.
   */
  Conflict: { readonly current: Version | null };
  /** The author chose to write the draft, `content`, over `current`. */
  Overwriting: { readonly current: Version; readonly content: string };
}>;
export const Phase = Data.taggedEnum<Phase>();

export interface Open {
  /**
   * The version on disk the draft is based on, or null once the document's
   * record left the workspace while the draft held unsaved edits.
   */
  readonly saved: Version | null;
  readonly draft: string;
  readonly access: State.Document["access"];
  readonly phase: Phase;
  /** Why the last read or write failed, until the next write starts or a read succeeds. */
  readonly error: Failure | null;
  /**
   * The writes that failed since the draft's base was last confirmed. Any of
   * them may have reached disk all the same, and a version on disk with one
   * of their texts holds the author's own edits.
   */
  readonly unconfirmed: ReadonlyArray<Attempt>;
  /** Whether the draft was last replaced from disk. */
  readonly external: boolean;
  /** How many times the draft was replaced by a version on disk. An editor takes each replacement. */
  readonly replaced: number;
}

export type Model = Data.TaggedEnum<{
  Loading: {};
  /** The document could not be read, so there is no text to edit. */
  Unopened: { readonly failure: Failure };
  /** The document is gone. */
  Unavailable: { readonly message: string };
  Open: Open;
}>;
export const Model = Data.taggedEnum<Model>();

export type Message = Data.TaggedEnum<{
  Read: { readonly content: State.DocumentContent; readonly external: boolean };
  ReadFailed: { readonly failure: Failure };
  /** The author asked to read a document that could not be opened again. */
  ReadRequested: {};
  Edited: { readonly draft: string };
  AccessChanged: { readonly access: State.Document["access"] };
  /**
   * Autosave or the author asked to write the draft over `saved`, or Studio
   * writes it `again` after a failure, which stays in view until it succeeds.
   */
  SaveRequested: { readonly again: boolean };
  /** The author asked to write the draft over the conflict's version at `revision`. */
  OverwriteRequested: { readonly revision: Version["revision"] };
  Written: { readonly saved: Version };
  WriteFailed: { readonly failure: Failure };
  Removed: {};
  /** The document's record left the workspace, with its view or alone. */
  Withdrawn: {};
  Conflicted: { readonly current: Version | null };
  SavedVersionTaken: {};
}>;
export const Message = Data.taggedEnum<Message>();

const version = (content: State.DocumentContent): Version => ({
  revision: content.revision,
  content: content.content,
});

/**
 * Whether the draft may hold edits that are not on disk: it differs from the
 * saved text, or a write failed and its text may stand on disk instead.
 */
export const dirty = (model: Model): boolean =>
  model._tag === "Open" && (model.draft !== model.saved?.content || model.unconfirmed.length > 0);

/**
 * Whether the model holds work the author has not let go of: edits that may
 * not be on disk, a write in flight, or a conflict.
 */
export const pending = (model: Model): boolean =>
  dirty(model) || (model._tag === "Open" && model.phase._tag !== "Idle");

const attempted = (model: Open, content: string): boolean =>
  model.unconfirmed.some((attempt) => attempt.content === content);

/**
 * Unsaved edits against `disk`, a version on disk the author has not taken.
 * The edits stay. A version that holds the author's text becomes their base,
 * the version they were made against leaves them unsaved, and any other is
 * the conflict's version.
 */
const against = (model: Open, disk: Version): Model => {
  if (disk.content === model.draft || attempted(model, disk.content)) {
    return Model.Open({
      ...model,
      saved: disk,
      phase: Phase.Idle(),
      error: null,
      unconfirmed: [],
    });
  }
  return disk.revision === model.saved?.revision
    ? Model.Open({ ...model, phase: Phase.Idle() })
    : Model.Open({ ...model, phase: Phase.Conflict({ current: disk }) });
};

/** The write in flight. */
const writing = (model: Open): Attempt | null => {
  switch (model.phase._tag) {
    case "Saving":
      return { revision: model.phase.revision, content: model.phase.content };
    case "Overwriting":
      return { revision: model.phase.current.revision, content: model.phase.content };
    default:
      return null;
  }
};

/** Whether `attempt` resends a write that failed and may yet stand on disk. */
const retrying = (model: Open, attempt: Attempt): boolean =>
  model.unconfirmed.some(
    ({ revision, content }) => revision === attempt.revision && content === attempt.content,
  );

export function transition(model: Model, message: Message): Model {
  switch (message._tag) {
    case "Read": {
      const saved = version(message.content);
      if (model._tag === "Open") {
        if (model.phase._tag !== "Idle" || dirty(model)) {
          return against(model, saved);
        }
        // A reread that trails a write the model already holds changes nothing.
        if (saved.revision === model.saved?.revision) {
          return Model.Open({ ...model, access: message.content.access, error: null });
        }
      }
      return Model.Open({
        saved,
        draft: saved.content,
        access: message.content.access,
        phase: Phase.Idle(),
        error: null,
        unconfirmed: [],
        external: message.external,
        replaced: model._tag === "Open" ? model.replaced + 1 : 0,
      });
    }
    case "ReadFailed":
      return model._tag === "Open"
        ? Model.Open({ ...model, error: message.failure })
        : Model.Unopened({ failure: message.failure });
    case "ReadRequested":
      return model._tag === "Unopened" ? Model.Loading() : model;
    case "AccessChanged":
      return model._tag === "Open" ? Model.Open({ ...model, access: message.access }) : model;
    case "Edited":
      return model._tag === "Open" && model.access === "edit"
        ? Model.Open({ ...model, draft: message.draft, external: false })
        : model;
    case "SaveRequested":
      return model._tag === "Open" &&
        model.saved !== null &&
        model.phase._tag === "Idle" &&
        model.access === "edit" &&
        dirty(model)
        ? Model.Open({
            ...model,
            phase: Phase.Saving({ revision: model.saved.revision, content: model.draft }),
            error: message.again ? model.error : null,
          })
        : model;
    case "OverwriteRequested": {
      if (model._tag !== "Open" || model.access !== "edit" || model.phase._tag !== "Conflict") {
        return model;
      }
      const { current } = model.phase;
      return current?.revision === message.revision
        ? Model.Open({
            ...model,
            phase: Phase.Overwriting({ current, content: model.draft }),
            error: null,
          })
        : model;
    }
    case "Written":
      return model._tag === "Open"
        ? Model.Open({
            ...model,
            saved: message.saved,
            phase: Phase.Idle(),
            error: null,
            unconfirmed: [],
          })
        : model;
    case "WriteFailed": {
      if (model._tag !== "Open") {
        return model;
      }
      const attempt = writing(model);
      if (attempt === null) {
        return model;
      }
      return Model.Open({
        ...model,
        phase:
          model.phase._tag === "Overwriting"
            ? Phase.Conflict({ current: model.phase.current })
            : Phase.Idle(),
        error: message.failure,
        unconfirmed: retrying(model, attempt) ? model.unconfirmed : [...model.unconfirmed, attempt],
      });
    }
    case "Removed":
      if (model._tag === "Open" && (dirty(model) || model.phase._tag === "Conflict")) {
        return Model.Open({ ...model, phase: Phase.Conflict({ current: null }) });
      }
      return Model.Unavailable({ message: "The file is no longer on disk." });
    case "Withdrawn":
      if (model._tag === "Open" && (dirty(model) || model.phase._tag === "Conflict")) {
        return Model.Open({
          ...model,
          saved: null,
          phase: Phase.Conflict({ current: null }),
          unconfirmed: [],
        });
      }
      return Model.Unavailable({ message: "The document is no longer in the view." });
    case "Conflicted":
      if (model._tag !== "Open") {
        return model;
      }
      return message.current === null
        ? Model.Open({ ...model, phase: Phase.Conflict({ current: null }) })
        : against(model, message.current);
    case "SavedVersionTaken": {
      if (model._tag !== "Open" || model.phase._tag !== "Conflict") {
        return model;
      }
      const { current } = model.phase;
      if (current === null) {
        return Model.Unavailable({ message: "The file is no longer on disk." });
      }
      return Model.Open({
        ...model,
        saved: current,
        draft: current.content,
        phase: Phase.Idle(),
        error: null,
        unconfirmed: [],
        external: true,
        replaced: model.replaced + 1,
      });
    }
  }
}

/** What the author sees about the document: one phase of its lifecycle. */
export type Status =
  | "loading"
  | "not-opened"
  | "unavailable"
  | "saved"
  | "unsaved"
  | "saving"
  | "external"
  | "conflict"
  /** The draft holds edits that could not be written. */
  | "not-saved"
  /** The file changed on disk and could not be read. The draft holds no edits. */
  | "stale";

export function status(model: Model): Status {
  switch (model._tag) {
    case "Loading":
      return "loading";
    case "Unopened":
      return "not-opened";
    case "Unavailable":
      return "unavailable";
    case "Open":
      if (model.phase._tag === "Conflict") {
        return "conflict";
      }
      if (model.error !== null) {
        return dirty(model) ? "not-saved" : "stale";
      }
      if (model.phase._tag !== "Idle") {
        return "saving";
      }
      if (dirty(model)) {
        return "unsaved";
      }
      return model.external ? "external" : "saved";
  }
}

/** Why the document's last read or write failed, or null after one that did not. */
export function failureOf(model: Model): Failure | null {
  switch (model._tag) {
    case "Open":
      return model.error;
    case "Unopened":
      return model.failure;
    default:
      return null;
  }
}

export interface Interface {
  readonly model: Atom.Atom<Model>;
  /**
   * Replace the draft. It is written 350 ms after the last edit, or as soon
   * as a write in flight or a conflict lets it be written after that.
   */
  readonly edit: (draft: string) => void;
  /** Write the draft now. */
  readonly save: () => void;
  /** Run the read or write that failed again. */
  readonly retry: () => void;
  /**
   * Drop the draft and take the version on disk that conflicts with it, or
   * leave a file that is gone.
   */
  readonly takeSaved: () => void;
  /** Overwrite the revision the author saw in the comparison. */
  readonly overwrite: (revision: Version["revision"]) => void;
}

type Command =
  | { readonly kind: "save"; readonly edit: number }
  | { readonly kind: "overwrite"; readonly edit: number; readonly revision: Version["revision"] }
  | { readonly kind: "retry"; readonly by: "author" | "studio" }
  | { readonly kind: "withdrawn" }
  | { readonly kind: "changed" };

const isConflict = (error: Workspace.CommandError): error is Api.SourceConflictProblem =>
  Schema.is(Api.SourceConflictProblem)(error);

/** Whether a save would write the draft now. */
const writable = (model: Model): boolean =>
  model._tag === "Open" && model.phase._tag === "Idle" && model.access === "edit" && dirty(model);

/** The document at `address`, until the scope that runs `make` closes. */
export const make = Effect.fnUntraced(function* (address: Workspace.Address) {
  const workspace = yield* Workspace.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const current = Atom.make<Model>(Model.Loading());
  yield* Atom.mount(current);
  const commands = yield* Queue.unbounded<Command>();
  const edits = yield* Queue.sliding<number>(1);
  // A due save may still be queued behind a request when typing resumes.
  let edit = 0;
  // A save asked for while the draft could not be written, or whose write met
  // a version on disk instead, waited out its 350 ms already. It starts once
  // the draft can be written, and an edit hands the draft back to autosave.
  let owed = false;
  const dispatch = (message: Message) => {
    registry.update(current, (model) => transition(model, message));
    const model = registry.get(current);
    if (!dirty(model)) {
      owed = false;
    } else if (owed && writable(model)) {
      owed = false;
      Queue.offerUnsafe(commands, { kind: "save", edit });
    }
  };

  /** The document's record in the workspace's records. */
  const record = (state: State.State): State.Document | undefined =>
    State.documents(state, address.view).find(({ path }) => path === address.path);

  const read = (external: boolean) =>
    workspace.readDocument(address).pipe(
      Effect.match({
        onSuccess: (content) => {
          const model = registry.get(current);
          // A version with the text of one failed write settles the others:
          // they met it instead, as a conflict would have answered.
          owed ||=
            model._tag === "Open" &&
            attempted(model, model.draft) &&
            attempted(model, content.content);
          dispatch(Message.Read({ content, external }));
        },
        onFailure: (error) => dispatch(Message.ReadFailed({ failure: failure(error) })),
      }),
    );

  const write = (model: Open, attempt: Attempt) =>
    workspace
      .writeDocument({ document: address, ...attempt, retry: retrying(model, attempt) })
      .pipe(
        Effect.match({
          onSuccess: (document) =>
            dispatch(
              Message.Written({
                saved: {
                  revision: document.revision ?? attempt.revision,
                  content: attempt.content,
                },
              }),
            ),
          onFailure: (error) => {
            if (!isConflict(error)) {
              dispatch(Message.WriteFailed({ failure: failure(error) }));
              return;
            }
            const model = registry.get(current);
            owed = model._tag === "Open" && model.draft === attempt.content;
            dispatch(
              Message.Conflicted({
                current: error.document === null ? null : version(error.document),
              }),
            );
          },
        }),
      );

  /**
   * Ask the model to start a write and send the write it started. The model
   * decides in the same step that it enters the write, so nothing the author
   * does between the request and the write can change what is written.
   */
  const start = (request: Message) =>
    Effect.suspend(() => {
      dispatch(request);
      const model = registry.get(current);
      if (model._tag !== "Open") {
        return Effect.void;
      }
      // Only `run` starts writes, one at a time, so a write phase is this one.
      const attempt = writing(model);
      if (attempt === null) {
        owed ||= request._tag === "SaveRequested" && dirty(model);
        return Effect.void;
      }
      owed = false;
      return write(model, attempt);
    });

  /** Bring the model to the document's record in the workspace. */
  const catchUp = Effect.gen(function* () {
    const model = registry.get(current);
    const records = yield* workspace.current;
    if (Option.isNone(records)) {
      return;
    }
    const document = record(records.value);
    if (document === undefined) {
      dispatch(Message.Withdrawn());
      return;
    }
    if (document.revision === null) {
      dispatch(Message.Removed());
      return;
    }
    if (model._tag !== "Open") {
      return yield* read(model._tag === "Unavailable");
    }
    if (document.access !== model.access) {
      dispatch(Message.AccessChanged({ access: document.access }));
    }
    const { phase } = model;
    // During a conflict the latest version on disk is the conflict's,
    // so a later return to the draft's base is a change to read. A record
    // that trails a write's answer reads back the revision the model
    // holds, which changes nothing.
    const latest = phase._tag === "Conflict" ? phase.current?.revision : model.saved?.revision;
    // A failed read leaves its error when the file returns to the revision the
    // model holds, so that version is read again.
    if (document.revision !== latest || (model.error !== null && !dirty(model))) {
      yield* read(true);
    }
  });

  const run = Effect.fnUntraced(function* (command: Command) {
    switch (command.kind) {
      case "save":
        if (command.edit === edit) {
          yield* start(Message.SaveRequested({ again: false }));
        }
        return;
      case "overwrite":
        if (command.edit === edit) {
          yield* start(Message.OverwriteRequested({ revision: command.revision }));
        }
        return;
      case "withdrawn":
        return dispatch(Message.Withdrawn());
      case "changed":
        return yield* catchUp;
      case "retry": {
        if (command.by === "author") {
          dispatch(Message.ReadRequested());
        }
        yield* catchUp;
        const model = registry.get(current);
        if (
          model._tag === "Open" &&
          model.error !== null &&
          writable(model) &&
          (command.by === "author" || !model.error.refused)
        ) {
          yield* start(Message.SaveRequested({ again: command.by === "studio" }));
        }
      }
    }
  });

  // changes starts with the latest snapshot, including edits made during this read.
  yield* read(false);

  yield* Effect.forkScoped(Stream.fromQueue(commands).pipe(Stream.runForEach(run)));
  // An edit writes once no further edit arrives for 350 ms.
  yield* Effect.forkScoped(
    Stream.fromQueue(edits).pipe(
      Stream.debounce("350 millis"),
      Stream.runForEach((edit) => Queue.offer(commands, { kind: "save", edit })),
    ),
  );
  yield* Effect.forkScoped(
    workspace.changes.pipe(
      Stream.map(record),
      Stream.changesWith((a, b) => a?.revision === b?.revision && a?.access === b?.access),
      Stream.runForEach((document) => {
        if (document === undefined) {
          // The path can return with the same revision before a pending read
          // finishes. Invalidate queued writes now and preserve the removal.
          edit += 1;
          owed = false;
          return Queue.offer(commands, { kind: "withdrawn" });
        }
        return Queue.offer(commands, { kind: "changed" });
      }),
    ),
  );
  yield* Effect.forkScoped(
    Effect.gen(function* () {
      yield* Effect.sleep("5 seconds");
      const model = registry.get(current);
      const idle = model._tag !== "Open" || model.phase._tag === "Idle";
      if (idle && failureOf(model)?.refused === false) {
        yield* Queue.offer(commands, { kind: "retry", by: "studio" });
      }
    }).pipe(Effect.forever),
  );
  return {
    model: Atom.readable((get) => get(current)),
    edit: (draft) => {
      owed = false;
      edit += 1;
      dispatch(Message.Edited({ draft }));
      Queue.offerUnsafe(edits, edit);
    },
    save: () => Queue.offerUnsafe(commands, { kind: "save", edit }),
    retry: () => Queue.offerUnsafe(commands, { kind: "retry", by: "author" }),
    // A removed file leaves the document unavailable. The stream's next
    // revision for the record opens it again.
    takeSaved: () => dispatch(Message.SavedVersionTaken()),
    overwrite: (revision) => Queue.offerUnsafe(commands, { kind: "overwrite", revision, edit }),
  } satisfies Interface;
});
