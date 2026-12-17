/**
 * Edit one source document of a view and keep it on disk.
 *
 * `make` reads the document, holds the author's draft, and writes the draft
 * 350 ms after the last edit, or at once on `save`, with `If-Match` on the
 * revision it read. It follows the document's record on the workspace
 * stream: a change on disk replaces a draft that has no unsaved edits, and
 * makes a draft with unsaved edits a conflict that carries the version on
 * disk, or null once the file is gone. Every later change on disk updates
 * that version and keeps the draft. The author resolves a conflict by taking
 * the version on disk or by writing the draft over it. Taking a removed file
 * drops the draft, and the document is unavailable until the file returns.
 *
 * `transition` is the model's pure lifecycle. Messages are past-tense facts.
 *
 * @module
 */
import * as Api from "@marimo-studio/protocol/Workspace";
import { Data, Effect, Option, Queue, Schema, Stream } from "effect";
import { Atom, AtomRegistry } from "effect/reactivity";

import { describe } from "./errors.ts";
import * as State from "./State.ts";
import * as Workspace from "./Workspace.ts";

/** A version of the document as it was on disk. */
export interface Version {
  readonly revision: State.DocumentContent["revision"];
  readonly content: string;
}

/** Where the draft stands against the file on disk. */
export type Phase = Data.TaggedEnum<{
  /** No write is in flight. */
  Idle: {};
  /** `content` is being written over `saved`. */
  Saving: { readonly content: string };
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
  /** The version on disk the draft is based on. */
  readonly saved: Version;
  readonly draft: string;
  readonly access: State.Document["access"];
  readonly phase: Phase;
  /** Why the last write failed, until the next one starts. */
  readonly error: string | null;
  /** Whether the draft was last replaced from disk. */
  readonly external: boolean;
  /** How many times the draft was replaced by a version on disk. An editor takes each replacement. */
  readonly replaced: number;
}

export type Model = Data.TaggedEnum<{
  Loading: {};
  Unavailable: { readonly message: string };
  Open: Open;
}>;
export const Model = Data.taggedEnum<Model>();

export type Message = Data.TaggedEnum<{
  Read: { readonly content: State.DocumentContent; readonly external: boolean };
  ReadFailed: { readonly message: string };
  Edited: { readonly draft: string };
  AccessChanged: { readonly access: State.Document["access"] };
  WriteStarted: { readonly content: string };
  Written: { readonly saved: Version };
  WriteFailed: { readonly message: string };
  Removed: {};
  Conflicted: { readonly current: Version | null };
  SavedVersionTaken: {};
}>;
export const Message = Data.taggedEnum<Message>();

const version = (content: State.DocumentContent): Version => ({
  revision: content.revision,
  content: content.content,
});

/** Whether the draft holds edits that are not on disk. */
export const dirty = (model: Model): boolean =>
  model._tag === "Open" && model.draft !== model.saved.content;

export function transition(model: Model, message: Message): Model {
  switch (message._tag) {
    case "Read": {
      const saved = version(message.content);
      if (model._tag === "Open" && (model.phase._tag !== "Idle" || dirty(model))) {
        // Unsaved edits stay. A version on disk that matches them, or the
        // version they were made against, resolves a conflict. Any other is
        // the conflict's version.
        if (message.content.content === model.draft) {
          return Model.Open({ ...model, saved, phase: Phase.Idle() });
        }
        return saved.revision === model.saved.revision
          ? Model.Open({ ...model, phase: Phase.Idle() })
          : Model.Open({ ...model, phase: Phase.Conflict({ current: saved }) });
      }
      return Model.Open({
        saved,
        draft: saved.content,
        access: message.content.access,
        phase: Phase.Idle(),
        error: null,
        external: message.external,
        replaced: model._tag === "Open" ? model.replaced + 1 : 0,
      });
    }
    case "ReadFailed":
      return model._tag === "Open"
        ? Model.Open({ ...model, error: message.message })
        : Model.Unavailable({ message: message.message });
    case "AccessChanged":
      return model._tag === "Open" ? Model.Open({ ...model, access: message.access }) : model;
    case "Edited":
      return model._tag === "Open" && model.access === "edit"
        ? Model.Open({ ...model, draft: message.draft, external: false })
        : model;
    case "WriteStarted": {
      if (model._tag !== "Open") {
        return model;
      }
      const { phase } = model;
      const next =
        phase._tag === "Conflict" && phase.current !== null
          ? Phase.Overwriting({ current: phase.current, content: message.content })
          : Phase.Saving({ content: message.content });
      return Model.Open({ ...model, phase: next, error: null });
    }
    case "Written":
      return model._tag === "Open"
        ? Model.Open({ ...model, saved: message.saved, phase: Phase.Idle() })
        : model;
    case "WriteFailed":
      if (model._tag !== "Open") {
        return model;
      }
      return Model.Open({
        ...model,
        phase:
          model.phase._tag === "Overwriting"
            ? Phase.Conflict({ current: model.phase.current })
            : Phase.Idle(),
        error: message.message,
      });
    case "Removed":
      if (model._tag === "Open" && (dirty(model) || model.phase._tag === "Conflict")) {
        return Model.Open({ ...model, phase: Phase.Conflict({ current: null }) });
      }
      return Model.Unavailable({ message: "The file is no longer on disk." });
    case "Conflicted":
      return model._tag === "Open"
        ? Model.Open({ ...model, phase: Phase.Conflict({ current: message.current }) })
        : model;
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
        external: true,
        replaced: model.replaced + 1,
      });
    }
  }
}

/** What the author sees about the document: one phase of its lifecycle. */
export type Status =
  | "loading"
  | "unavailable"
  | "saved"
  | "unsaved"
  | "saving"
  | "external"
  | "conflict"
  | "error";

export function status(model: Model): Status {
  switch (model._tag) {
    case "Loading":
      return "loading";
    case "Unavailable":
      return "unavailable";
    case "Open":
      switch (model.phase._tag) {
        case "Conflict":
          return "conflict";
        case "Saving":
        case "Overwriting":
          return "saving";
        case "Idle":
          if (model.error !== null) {
            return "error";
          }
          if (model.draft !== model.saved.content) {
            return "unsaved";
          }
          return model.external ? "external" : "saved";
      }
  }
}

export interface Interface {
  readonly model: Atom.Atom<Model>;
  /** Replace the draft. It is written 350 ms after the last edit. */
  readonly edit: (draft: string) => void;
  /** Write the draft now. */
  readonly save: () => void;
  /**
   * Drop the draft and take the version on disk that conflicts with it, or
   * leave a file that is gone.
   */
  readonly takeSaved: () => void;
  /** Overwrite the revision the author saw in the comparison. */
  readonly overwrite: (revision: Version["revision"]) => void;
}

type Command =
  | { readonly kind: "save" }
  | { readonly kind: "overwrite"; readonly revision: Version["revision"] }
  | { readonly kind: "changed" };

const isConflict = (error: Workspace.CommandError): error is Api.SourceConflictProblem =>
  Schema.is(Api.SourceConflictProblem)(error);

/** The document at `address`, until the scope that runs `make` closes. */
export const make = Effect.fnUntraced(function* (address: Workspace.Address) {
  const workspace = yield* Workspace.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const current = Atom.make<Model>(Model.Loading());
  yield* Atom.mount(current);
  const dispatch = (message: Message) =>
    registry.update(current, (model) => transition(model, message));
  const commands = yield* Queue.unbounded<Command>();
  const edits = yield* Queue.sliding<void>(1);

  /** The document's record in the workspace's records. */
  const record = (state: State.State): State.Document | undefined =>
    State.documents(state, address.view).find(({ path }) => path === address.path);

  const read = (external: boolean) =>
    workspace.readDocument(address).pipe(
      Effect.match({
        onSuccess: (content) => dispatch(Message.Read({ content, external })),
        onFailure: (error) => dispatch(Message.ReadFailed({ message: describe(error) })),
      }),
    );

  const write = (against: Version, content: string) =>
    Effect.suspend(() => {
      dispatch(Message.WriteStarted({ content }));
      return workspace
        .writeDocument({ document: address, revision: against.revision, content })
        .pipe(
          Effect.match({
            onSuccess: (document) => {
              dispatch(
                Message.Written({
                  saved: { revision: document.revision ?? against.revision, content },
                }),
              );
              // Edits made while the write was in flight are written next.
              if (dirty(registry.get(current))) {
                Queue.offerUnsafe(edits, undefined);
              }
            },
            onFailure: (error) =>
              dispatch(
                isConflict(error)
                  ? Message.Conflicted({
                      current: error.document === null ? null : version(error.document),
                    })
                  : Message.WriteFailed({ message: describe(error) }),
              ),
          }),
        );
    });

  /** The revision of the last record the stream reported, once it reported one. */
  let streamed: string | null | undefined;

  const run = Effect.fnUntraced(function* (command: Command) {
    const model = registry.get(current);
    if (model._tag !== "Open") {
      if (command.kind === "changed" && model._tag === "Unavailable") {
        yield* read(true);
      }
      return;
    }
    switch (command.kind) {
      case "save":
        if (model.phase._tag === "Idle" && model.access === "edit" && dirty(model)) {
          yield* write(model.saved, model.draft);
        }
        return;
      case "overwrite":
        if (
          model.access === "edit" &&
          model.phase._tag === "Conflict" &&
          model.phase.current?.revision === command.revision
        ) {
          yield* write(model.phase.current, model.draft);
        }
        return;
      case "changed": {
        const document = Option.getOrUndefined(
          Option.flatMapNullishOr(yield* workspace.current, record),
        );
        if (document === undefined) {
          return;
        }
        if (document.access !== model.access) {
          dispatch(Message.AccessChanged({ access: document.access }));
        }
        const { phase } = model;
        const first = streamed === undefined;
        streamed = document.revision;
        // During a conflict the latest version on disk is the conflict's,
        // so a later return to the draft's base is a change to read. The
        // stream's first record can trail a write's answer, so its base
        // revision carries nothing new.
        const latest =
          phase._tag === "Conflict" || phase._tag === "Overwriting"
            ? phase.current?.revision
            : model.saved.revision;
        if (document.revision === null) {
          dispatch(Message.Removed());
          return;
        }
        if (document.revision === latest || (first && document.revision === model.saved.revision)) {
          return;
        }
        yield* read(true);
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
      Stream.runForEach(() => Queue.offer(commands, { kind: "save" })),
    ),
  );
  yield* Effect.forkScoped(
    workspace.changes.pipe(
      Stream.map(record),
      Stream.changesWith((a, b) => a?.revision === b?.revision && a?.access === b?.access),
      Stream.runForEach(() => Queue.offer(commands, { kind: "changed" })),
    ),
  );
  return {
    model: Atom.readable((get) => get(current)),
    edit: (draft) => {
      dispatch(Message.Edited({ draft }));
      Queue.offerUnsafe(edits, undefined);
    },
    save: () => Queue.offerUnsafe(commands, { kind: "save" }),
    // A removed file leaves the document unavailable. The stream's next
    // revision for the record opens it again.
    takeSaved: () => dispatch(Message.SavedVersionTaken()),
    overwrite: (revision) => Queue.offerUnsafe(commands, { kind: "overwrite", revision }),
  } satisfies Interface;
});
