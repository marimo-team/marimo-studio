/*
 * Copyright 2026 Marimo. Licensed under the Apache License, Version 2.0.
 */

/**
 * Reconcile the edits a page makes to its controls and widgets with the
 * runtime's widget state and messages.
 *
 * Each control and each top-level member of a widget model's state is a
 * field. With no edit pending, a field shows what the runtime last
 * reported. An edit the page sends makes its field pending: the page shows
 * the new value at once, and the runtime's reports of a pending value, or
 * of the value the field showed before its pending edits, are the runtime
 * catching up and leave it shown. The runtime applies a field's edits in
 * the order the page sent them, so a message that reports the value of a
 * pending edit confirms that edit and every earlier one, and leaves later
 * ones pending. Edits may share a value, so a read confirms an edit only
 * when it is the field's one pending edit and the read reports a change to
 * its value since the field's last report.
 *
 * Any other value came from another writer. A message shows it at once. A
 * read shows it once the host answered the newest edit's send, and holds it
 * until then. When the newest edit's wait ends, the field shows the last
 * value a read reported since that edit, so a page converges on the
 * runtime's value even when another writer set a value one of its own
 * edits had. When the send fails, the field shows the runtime's last
 * reported value. `tests/model-check/Controls.tla` models this rule.
 *
 * @module
 */
import type * as Widgets from "@marimo-studio/notebook/Widgets";

import { Equal, Option, Schema } from "effect";

import type { Notification } from "./bundle.ts";

type Json = Schema.Json;

const EsmSpec = Schema.NullOr(Schema.Struct({ url: Schema.String, hash: Schema.String }));
type EsmSpec = typeof EsmSpec.Type;

const Patch = Schema.Struct({
  method: Schema.Literals(["open", "update"]),
  state: Schema.Record(Schema.String, Schema.Json),
  buffer_paths: Schema.Array(Schema.Array(Schema.Union([Schema.String, Schema.Number]))),
  buffers: Schema.Array(Schema.String),
  esm_spec: Schema.optionalKey(EsmSpec),
});
// The notifications whose fields this module tracks. Others pass through.
const Tracked = Schema.Union([
  Schema.Struct({
    op: Schema.Literal("send-ui-element-message"),
    ui_element: Schema.String,
    message: Schema.Struct({ type: Schema.Literal("marimo-ui-value-update"), value: Schema.Json }),
  }),
  Schema.Struct({ op: Schema.Literal("remove-ui-elements"), cell_id: Schema.String }),
  Schema.Struct({ op: Schema.Literal("model-lifecycle"), model_id: Schema.String, message: Patch }),
  Schema.Struct({
    op: Schema.Literal("model-lifecycle"),
    model_id: Schema.String,
    message: Schema.Struct({ method: Schema.Literal("close") }),
  }),
]);
const decodeTracked = Schema.decodeUnknownOption(Tracked);

/** How a widget's state names another model: anywidget's reference, and the one ipywidgets writes. */
const REFERENCE = /"(?:anywidget:|IPY_MODEL_)([^"\\]+)"/g;

/** One field's part of a model patch: its state member and the buffers inside it. */
interface Part {
  readonly state: Readonly<Record<string, Json>>;
  readonly buffer_paths: ReadonlyArray<ReadonlyArray<string | number>>;
  readonly buffers: ReadonlyArray<string>;
}

// A binary-only member may be named in `buffer_paths` and absent from `state`.
function* parts(patch: Part): Generator<readonly [string, Part]> {
  const names = new Set([
    ...Object.keys(patch.state),
    ...patch.buffer_paths.map((path) => String(path[0])),
  ]);
  for (const name of names) {
    const indices = patch.buffer_paths.flatMap((path, index) =>
      String(path[0]) === name ? [index] : [],
    );
    const value = patch.state[name];
    yield [
      name,
      {
        state: value === undefined ? {} : { [name]: value },
        buffer_paths: indices.map((index) => patch.buffer_paths[index] ?? []),
        buffers: indices.map((index) => patch.buffers[index] ?? ""),
      },
    ];
  }
}

const join = (fields: ReadonlyArray<Part>): Part => ({
  state: Object.fromEntries(fields.flatMap((field) => Object.entries(field.state))),
  buffer_paths: fields.flatMap((field) => field.buffer_paths),
  buffers: fields.flatMap((field) => field.buffers),
});

const uiValue = (id: string, value: Json): Notification => ({
  op: "send-ui-element-message",
  ui_element: id,
  message: { type: "marimo-ui-value-update", value },
});

const modelPatch = (
  id: string,
  method: "open" | "update",
  part: Part,
  esm: EsmSpec | undefined,
): Notification => ({
  op: "model-lifecycle",
  model_id: id,
  message: esm === undefined ? { method, ...part } : { method, ...part, esm_spec: esm },
});

interface Edit<A> {
  readonly key: string;
  readonly expected: A;
}

interface Pending<A> {
  /** The edits the runtime has not reported, oldest first. The page shows the last. */
  readonly edits: readonly [Edit<A>, ...Array<Edit<A>>];
  readonly baseline: Option.Option<A>;
  /** The host answered the newest edit's send. */
  readonly answered: boolean;
  /** The last value a read reported since the newest edit. */
  readonly reported: Option.Option<A>;
}

class Field<A> {
  #pending: Pending<A> | null = null;
  #confirmed: Option.Option<A> = Option.none();
  visible: Option.Option<A> = Option.none();

  begin(key: string, expected: A, baseline?: A) {
    const pending = this.#pending;
    const before = Option.orElse(this.visible, () => Option.fromUndefinedOr(baseline));
    this.visible = Option.some(expected);
    this.#pending = {
      edits: [...(pending?.edits ?? []), { key, expected }],
      baseline: pending?.baseline ?? before,
      answered: false,
      reported: Option.none(),
    };
  }

  /** Whether the runtime reporting `value` may still be catching up on the pending edits. */
  #catchingUp(pending: Pending<A>, value: A): boolean {
    return (
      (Option.isSome(pending.baseline) && Equal.equals(pending.baseline.value, value)) ||
      pending.edits.some((edit) => Equal.equals(edit.expected, value))
    );
  }

  #show(value: A): Option.Option<A> {
    this.#pending = null;
    this.visible = Option.some(value);
    return this.visible;
  }

  /** Record a value the runtime sent, and return whether the page should show it. */
  message(value: A): boolean {
    const pending = this.#pending;
    this.#confirmed = Option.some(value);
    const index = pending?.edits.findIndex((edit) => Equal.equals(edit.expected, value)) ?? -1;
    if (pending === null || index === -1) {
      this.#pending = null;
      this.visible = this.#confirmed;
      return true;
    }
    const [next, ...later] = pending.edits.slice(index + 1);
    // The runtime holds the confirmed value until it applies the later edits.
    const reported = Option.some(value);
    this.#pending =
      next === undefined
        ? null
        : { ...pending, edits: [next, ...later], baseline: reported, reported };
    return false;
  }

  /** Record a value a read reported, and return whether the page should show it. */
  sync(value: A): boolean {
    const pending = this.#pending;
    const previous = this.#confirmed;
    this.#confirmed = Option.some(value);
    if (pending === null) {
      const changed = Option.isNone(previous) || !Equal.equals(previous.value, value);
      if (changed) {
        this.visible = this.#confirmed;
      }
      return changed;
    }
    const [only, ...later] = pending.edits;
    const changed = Option.isNone(previous) || !Equal.equals(previous.value, value);
    if (later.length === 0 && changed && Equal.equals(only.expected, value)) {
      this.#pending = null;
      return false;
    }
    if (pending.answered && !this.#catchingUp(pending, value)) {
      this.#show(value);
      return true;
    }
    this.#pending = { ...pending, reported: Option.some(value) };
    return false;
  }

  /**
   * Settle the edit sent under `key`, and return the value the page should
   * show instead, if any. Only the newest edit counts, and settling it
   * settles the earlier ones too.
   */
  release(key: string, reason: Release): Option.Option<A> {
    const pending = this.#pending;
    const newest = pending?.edits.at(-1);
    if (pending === null || newest?.key !== key) {
      return Option.none();
    }
    const { reported } = pending;
    switch (reason) {
      case "rejected":
        return this.cancel();
      case "answered":
        if (Option.isSome(reported) && !this.#catchingUp(pending, reported.value)) {
          return this.#show(reported.value);
        }
        this.#pending = { ...pending, answered: true };
        return Option.none();
      case "expired":
        if (Option.isSome(reported) && !Equal.equals(reported.value, newest.expected)) {
          return this.#show(reported.value);
        }
        // No read disagreed: the next read applies as it is.
        this.#pending = null;
        this.#confirmed = Option.none();
        return Option.none();
    }
  }

  cancel(): Option.Option<A> {
    const pending = this.#pending;
    if (pending === null) {
      return Option.none();
    }
    this.#pending = null;
    const previous = Option.orElse(this.#confirmed, () => pending.baseline);
    if (Option.isSome(previous)) {
      this.visible = previous;
    }
    return previous;
  }
}

/** What a page edit expects, and how to take it back. */
export interface Receipt {
  /** The send failed: the notifications that restore what the runtime last reported. */
  readonly reject: () => ReadonlyArray<Notification>;
  /** The host answered the send: the notifications that show another writer's value a read reported. */
  readonly answer: () => ReadonlyArray<Notification>;
  /** The wait for confirmation ended: the notifications that show what a read reported since the edit. */
  readonly expire: () => ReadonlyArray<Notification>;
}

type Release = "rejected" | "answered" | "expired";

const field = <A>(fields: Map<string, Field<A>>, name: string): Field<A> => {
  let found = fields.get(name);
  if (found === undefined) {
    found = new Field<A>();
    fields.set(name, found);
  }
  return found;
};

/** The fields of one runtime's controls and widget models, as one page shows them. */
export class WidgetUpdates {
  readonly #controls = new Map<string, Field<Json>>();
  readonly #models = new Map<string, Map<string, Field<Part>>>();
  readonly #opened = new Map<string, EsmSpec | undefined>();

  #model(id: string): Map<string, Field<Part>> {
    let fields = this.#models.get(id);
    if (fields === undefined) {
      fields = new Map();
      this.#models.set(id, fields);
    }
    return fields;
  }

  /** Whether the page holds the state of the open model `id`. */
  holds(id: string): boolean {
    return this.#opened.has(id);
  }

  /** Whether `message` gives a model a state that names a model the page holds no state of. */
  lacks(message: Notification): boolean {
    const tracked = Option.getOrUndefined(decodeTracked(message));
    if (tracked?.op !== "model-lifecycle" || tracked.message.method === "close") {
      return false;
    }
    const state = JSON.stringify(tracked.message.state);
    return Array.from(state.matchAll(REFERENCE)).some(([, id = ""]) => !this.#opened.has(id));
  }

  /** The values and open models a newly mounted renderer should show. */
  visible(): ReadonlyArray<Notification> {
    return [
      ...Array.from(this.#controls).flatMap(([id, field]) =>
        Option.toArray(Option.map(field.visible, (value) => uiValue(id, value))),
      ),
      ...Array.from(this.#opened, ([id, esm]) => {
        const fields = this.#models.get(id)?.values() ?? [];
        const visible = Array.from(fields).flatMap((field) => Option.toArray(field.visible));
        return modelPatch(id, "open", join(visible), esm);
      }),
    ];
  }

  /** Apply a local edit to other renderers following the same runtime. */
  preview(request: Widgets.Request): ReadonlyArray<Notification> {
    if (request.kind === "set_values") {
      return Object.entries(request.values).map(([id, value]) => uiValue(id, value));
    }
    if (
      request.kind === "model" &&
      request.message.kind === "update" &&
      this.#opened.has(request.model_id)
    ) {
      return [
        modelPatch(
          request.model_id,
          "update",
          { ...request.message, buffers: request.buffers },
          undefined,
        ),
      ];
    }
    return [];
  }

  /** Mark the fields `request` changes as pending under `key`. Null when it changes none. */
  begin(
    request: Widgets.Request,
    key: string,
    previous?: Readonly<Record<string, Json>>,
  ): Receipt | null {
    const touched: Array<(reason: Release) => Option.Option<Notification>> = [];
    if (request.kind === "set_values") {
      for (const [id, value] of Object.entries(request.values)) {
        const control = field(this.#controls, id);
        control.begin(key, value, previous?.[id]);
        touched.push((reason) =>
          this.#controls.get(id) === control
            ? Option.map(control.release(key, reason), (confirmed) => uiValue(id, confirmed))
            : Option.none(),
        );
      }
    } else if (request.kind === "model" && request.message.kind === "update") {
      const fields = this.#model(request.model_id);
      const patch = { ...request.message, buffers: request.buffers };
      for (const [name, part] of parts(patch)) {
        const member = field(fields, name);
        member.begin(key, part);
        touched.push((reason) =>
          this.#models.get(request.model_id) === fields
            ? Option.map(member.release(key, reason), (confirmed) =>
                modelPatch(request.model_id, "update", confirmed, undefined),
              )
            : Option.none(),
        );
      }
    }
    if (touched.length === 0) {
      return null;
    }
    const release = (reason: Release) => touched.flatMap((each) => Option.toArray(each(reason)));
    return {
      reject: () => release("rejected"),
      answer: () => release("answered"),
      expire: () => release("expired"),
    };
  }

  /** Restore runtime values when writes stop reaching the runtime. */
  cancel(): ReadonlyArray<Notification> {
    return [
      ...Array.from(this.#controls).flatMap(([id, control]) =>
        Option.toArray(Option.map(control.cancel(), (value) => uiValue(id, value))),
      ),
      ...Array.from(this.#models).flatMap(([id, fields]) => {
        const restored = Array.from(fields.values()).flatMap((field) =>
          Option.toArray(field.cancel()),
        );
        return restored.length === 0 ? [] : [modelPatch(id, "update", join(restored), undefined)];
      }),
    ];
  }

  /** The notifications that bring the page to `state`, leaving pending fields as the page shows them. */
  sync(state: Widgets.State): ReadonlyArray<Notification> {
    const notifications: Array<Notification> = [];
    for (const [id, value] of Object.entries(state.values)) {
      if (field(this.#controls, id).sync(value)) {
        notifications.push(uiValue(id, value));
      }
    }
    const open = new Set<string>();
    for (const body of state.models) {
      const model = Option.getOrUndefined(decodeTracked(body));
      if (model?.op !== "model-lifecycle" || model.message.method === "close") {
        continue;
      }
      open.add(model.model_id);
      const known = this.#opened.has(model.model_id);
      const esm = model.message.esm_spec;
      if (!known || esm !== undefined) {
        this.#opened.set(model.model_id, esm);
      }
      const fields = this.#model(model.model_id);
      const visible: Array<Part> = [];
      for (const [name, part] of parts(model.message)) {
        if (field(fields, name).sync(part)) {
          visible.push(part);
        }
      }
      // A model the page has not opened needs its whole state.
      if (!known) {
        notifications.push(body);
      } else if (visible.length > 0) {
        notifications.push(modelPatch(model.model_id, "update", join(visible), undefined));
      }
    }
    for (const id of this.#models.keys()) {
      if (open.has(id)) {
        continue;
      }
      this.#models.delete(id);
      this.#opened.delete(id);
      notifications.push({ op: "model-lifecycle", model_id: id, message: { method: "close" } });
    }
    return notifications;
  }

  /** The part of a runtime message the page should apply, or null when none of it should. */
  receive(message: Notification): Notification | null {
    const tracked = Option.getOrUndefined(decodeTracked(message));
    if (tracked === undefined) {
      return message;
    }
    switch (tracked.op) {
      case "send-ui-element-message":
        return field(this.#controls, tracked.ui_element).message(tracked.message.value)
          ? message
          : null;
      case "remove-ui-elements":
        for (const id of this.#controls.keys()) {
          if (id.startsWith(`${tracked.cell_id}-`)) {
            this.#controls.delete(id);
          }
        }
        return message;
      case "model-lifecycle": {
        const patch = tracked.message;
        if (patch.method === "close") {
          this.#models.delete(tracked.model_id);
          this.#opened.delete(tracked.model_id);
          return message;
        }
        if (patch.method === "open") {
          this.#models.delete(tracked.model_id);
        }
        if (
          patch.method === "open" ||
          (patch.esm_spec !== undefined && this.#opened.has(tracked.model_id))
        ) {
          this.#opened.set(tracked.model_id, patch.esm_spec);
        }
        const fields = this.#model(tracked.model_id);
        const visible: Array<Part> = [];
        let skipped = false;
        for (const [name, part] of parts(patch)) {
          if (field(fields, name).message(part)) {
            visible.push(part);
          } else {
            skipped = true;
          }
        }
        if (!skipped) {
          return message;
        }
        if (visible.length === 0) {
          return null;
        }
        return modelPatch(tracked.model_id, patch.method, join(visible), patch.esm_spec);
      }
    }
  }
}
