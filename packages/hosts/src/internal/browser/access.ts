/**
 * What a `browser` page reaches, and what its streams carry, as Studio's
 * gateway decides both.
 *
 * A request names an operation through its route. The page reaches an
 * operation the in-browser host serves and the view's grant names: an
 * operation nobody serves answers `unsupported-operation`, then one outside
 * the grant `forbidden`. `host`, `project`, and `notebook` records list the
 * operations the page reaches. A value read names a value the grant holds,
 * resolved as the gateway resolves it. A `marimo` event carrying a widget
 * notification becomes a `custom` widget message for a page that reaches the
 * widget operations, and every other `marimo` event is dropped, as are the
 * events of the page host's own runs.
 *
 * @module
 */
import type * as Browser from "@marimo-studio/protocol/Browser";

import { compile, hostTarget } from "@marimo-studio/protocol/experimental/ValueNames";
import * as Widgets from "@marimo-studio/protocol/experimental/Widgets";
import * as Operations from "@marimo-studio/protocol/Operations";
import { Option, Schema } from "effect";

import type { Frame } from "./records.ts";

import { routes } from "../routes.ts";
import { Keyed, MarimoData, Narrowed, Notification } from "./records.ts";

const STREAMS = new Set(["events", "notebook.events"]);

/** The stable operations, which the in-browser host serves when it advertises them. */
export const STABLE: ReadonlySet<string> = new Set(
  routes
    .values()
    .map((route) => route.operation)
    .filter((operation) => !operation.startsWith("studio.") && !STREAMS.has(operation)),
);

// A host offering `runtime.run` or `runtime.execute` accepts these, so
// either one permits them, as in the reference host.
const IMPLIED = new Map([
  ["runtime.interrupt", ["runtime.run", "runtime.execute"]],
  ["runtime.cancel", ["runtime.run", "runtime.execute"]],
]);

/** A value the page reads: its variable, pointer, transform, and media types. */
export type Value = typeof Browser.Value.Type;

export interface Grant {
  readonly operations: ReadonlySet<string>;
  /** The values the page reads, by name. */
  readonly values: ReadonlyMap<string, Value>;
  /** Whether the page reads any selector besides. */
  readonly anyValue: boolean;
}

/**
 * The types a request for `accept` reads `value` in: `accept` itself, or for
 * a value that fixes its own types, each requested type the value also lists,
 * in the request's order. Entries match by equality, so the display range
 * matches only itself. Empty when the two lists share none.
 */
export const sharedTypes = (value: Value, accept: ReadonlyArray<string>): ReadonlyArray<string> =>
  value.fixed_accept ? accept.filter((type) => value.accept.includes(type)) : accept;

/**
 * The value `name` reads for a page with `grant`, or undefined when the page
 * may not read it. A host's name for a value the grant holds, such as
 * `order-counts@display`, reads that value in `sharedTypes` of the host's
 * media types. A value that shares none keeps its own, so a read of it
 * answers `not-acceptable`. With `anyValue`, any other selector reads its
 * variable at its pointer.
 */
export const resolve = (grant: Grant, name: string): Value | undefined => {
  const declared = grant.values.get(name);
  if (declared !== undefined) {
    return declared;
  }
  const { target, accept } = hostTarget(name);
  const base = grant.values.get(target);
  if (base !== undefined) {
    const shared = sharedTypes(base, accept);
    return shared.length === 0 ? base : { ...base, accept: shared };
  }
  const compiled = compile(target);
  if (compiled.kind === "invalid" || !grant.anyValue) {
    return undefined;
  }
  return {
    variable: compiled.root,
    pointer: compiled.pointer,
    transform: null,
    accept,
    fixed_accept: false,
  };
};

export type Refusal = "unsupported-operation" | "forbidden";

export interface Access {
  /** Why `operation` is refused, or undefined when the page reaches it. */
  readonly check: (operation: string) => Refusal | undefined;
  /** The `operations` of a `host`, `project`, or `notebook` record. */
  readonly narrow: (kind: string, advertised: ReadonlyArray<string>) => ReadonlyArray<string>;
  /** The value `name` reads, or undefined when the grant does not allow it. */
  readonly resolve: (name: string) => Value | undefined;
  readonly followsWidgets: boolean;
}

/**
 * The capability operations the page host serves beside a host that
 * advertises `offered`: the widget operations over the worker's kernel
 * commands, and value reads when it can emulate them over `runtime.execute`.
 */
export const emulated = (offered: Iterable<string>): ReadonlySet<string> => {
  const operations = new Set<string>([Operations.WidgetRead, Operations.WidgetSend]);
  if (new Set(offered).has("runtime.execute")) {
    operations.add(Operations.ValueRead);
  }
  return operations;
};

/** Why a page with `grant` is refused `operation` on a host that advertises `offered`. */
const refusal = (
  operation: string,
  offered: ReadonlySet<string>,
  grant: Grant,
): Refusal | undefined => {
  const extended = emulated(offered);
  const served = (option: string) =>
    STREAMS.has(option) || extended.has(option) || (STABLE.has(option) && offered.has(option));
  const accepted = IMPLIED.get(operation) ?? [operation];
  if (!accepted.some(served)) {
    return "unsupported-operation";
  }
  if (!accepted.some((option) => served(option) && grant.operations.has(option))) {
    return "forbidden";
  }
  return undefined;
};

/**
 * The access of a page with `grant` to a host that advertises `offered`.
 * A record lists exactly the operations that `check` allows on a host that
 * advertises the record's own `operations`: those operations in their
 * advertised order, then on a `host` or `notebook` record the capability
 * operations the page host serves beside them.
 */
export const access = (offered: ReadonlySet<string>, grant: Grant): Access => {
  const check = (operation: string) => refusal(operation, offered, grant);
  return {
    check,
    narrow: (kind, advertised) => {
      const listed = new Set(advertised);
      const candidates = advertised.filter((operation) => STABLE.has(operation));
      if (kind !== "project") {
        candidates.push(...[...emulated(listed)].sort());
      }
      return [...new Set(candidates)].filter(
        (operation) => refusal(operation, listed, grant) === undefined,
      );
    },
    resolve: (name) => resolve(grant, name),
    followsWidgets:
      check(Operations.WidgetRead) === undefined || check(Operations.WidgetSend) === undefined,
  };
};

/** The `op` of each marimo notification a widget message carries. */
const WIDGET_NOTIFICATIONS = new Set([
  "send-ui-element-message",
  "remove-ui-elements",
  "model-lifecycle",
  "function-call-result",
]);

const NARROWED = new Set(["host", "project", "notebook"]);

const decodeKeyed = Schema.decodeUnknownOption(Keyed);
const decodeMarimo = Schema.decodeUnknownOption(MarimoData);
const decodeNotification = Schema.decodeUnknownOption(Notification);
const decodeRecord = Schema.decodeUnknownOption(Narrowed);
const decodeOperations = Schema.decodeUnknownOption(Schema.Array(Schema.String));

const widgetMessage = (frame: Frame, now: Date): Frame | undefined => {
  const marimo = Option.getOrUndefined(decodeMarimo(frame.data))?.marimo;
  const notification = Option.getOrUndefined(decodeNotification(marimo));
  if (marimo === undefined || notification === undefined) {
    return undefined;
  }
  if (!WIDGET_NOTIFICATIONS.has(notification.op)) {
    return undefined;
  }
  const custom = { type: Widgets.MessageType, data: { message: marimo } };
  // marimo publishes its notifications without a time, so the host stamps
  // the moment it relays one.
  const time = now.toISOString();
  const call = notification.function_call_id;
  const data =
    notification.op === "function-call-result" && call !== undefined && call !== null
      ? { custom, time, request_id: call }
      : { custom, time };
  return frame.id === undefined
    ? { event: "custom", data }
    : { event: "custom", id: frame.id, data };
};

/**
 * The frame a page with `access` receives in place of `frame`, or undefined
 * to drop it. `own` tells the request keys of the page host's own runs, and
 * `now` stamps a widget message.
 */
export const decide = (
  frame: Frame,
  access: Access,
  own: (key: string) => boolean,
  now: Date,
): Frame | undefined => {
  if (frame.event === "marimo") {
    return access.followsWidgets ? widgetMessage(frame, now) : undefined;
  }
  const key = Option.getOrUndefined(decodeKeyed(frame.data))?.request_id;
  if (key !== undefined && key !== null && own(key)) {
    return undefined;
  }
  if (!NARROWED.has(frame.event)) {
    return frame;
  }
  const record = Option.getOrUndefined(decodeRecord(frame.data[frame.event]));
  const advertised = Option.getOrUndefined(decodeOperations(record?.["operations"]));
  if (record === undefined || advertised === undefined) {
    return undefined;
  }
  const operations = access.narrow(frame.event, advertised);
  return {
    ...frame,
    data: { ...frame.data, [frame.event]: { ...record, operations } },
  };
};
