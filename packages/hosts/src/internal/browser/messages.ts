/**
 * The messages between a `browser` page and the worker that runs its
 * notebook.
 *
 * The page starts the worker with `start`, then subscribes to streams,
 * calls host operations, and sends kernel commands, each under an `id` it
 * picks. Every subscription answers its events in order, then `subscribed`
 * once its snapshot and replay are sent, and `closed` if the worker ends it.
 * Every `call` and `command` gets one `reply`. A worker that cannot start
 * answers `failed` and serves nothing.
 *
 * @module
 */
import type { Json } from "./records.ts";

/** Where the worker finds Pyodide, marimo, and the notebook. */
export interface Start {
  readonly kind: "start";
  /** The Pyodide distribution, ending in `/`. */
  readonly pyodide: string;
  /** The marimo wheel. */
  readonly wheel: string;
  readonly filename: string;
  readonly source: string;
}

/**
 * Follow the catalog stream, or the notebook's stream, from `cursor`,
 * keeping the event kinds `kinds` names, comma-separated, or every kind.
 */
export interface Subscribe {
  readonly kind: "subscribe";
  readonly id: string;
  readonly stream: "catalog" | "notebook";
  readonly cursor: string | null;
  readonly kinds: string | null;
  readonly runId: string | null;
}

export interface Unsubscribe {
  readonly kind: "unsubscribe";
  readonly id: string;
}

/**
 * A host operation as marimo's in-browser host takes it: the operation's
 * name, its path parameters, the headers it reads, and its decoded body.
 */
export interface OperationCall {
  readonly operation: string;
  readonly params: Readonly<Record<string, string>>;
  readonly headers: Readonly<Record<string, string>>;
  readonly body?: Json;
}

export interface Call {
  readonly kind: "call";
  readonly id: string;
  readonly call: OperationCall;
}

/** A command for marimo's kernel, as marimo's frontend encodes it. */
export type KernelCommand =
  | {
      readonly type: "update-ui-element";
      readonly objectIds: ReadonlyArray<string>;
      readonly values: ReadonlyArray<Json>;
      readonly token: string;
    }
  | {
      readonly type: "model";
      readonly modelId: string;
      readonly message:
        | {
            readonly method: "update";
            readonly state: Readonly<Record<string, Json>>;
            readonly bufferPaths: ReadonlyArray<ReadonlyArray<string | number>>;
          }
        | { readonly method: "custom"; readonly content: Json };
      readonly buffers: ReadonlyArray<string>;
    }
  | {
      readonly type: "invoke-function";
      readonly functionCallId: string;
      readonly namespace: string;
      readonly functionName: string;
      readonly args: Json;
    };

export interface Command {
  readonly kind: "command";
  readonly id: string;
  readonly command: KernelCommand;
}

export type ToWorker = Start | Subscribe | Unsubscribe | Call | Command;

/** One event of a subscription, as marimo's host encodes it. */
export interface Event {
  readonly kind: "event";
  readonly id: string;
  readonly event: string;
}

export interface Subscribed {
  readonly kind: "subscribed";
  readonly id: string;
}

export interface Closed {
  readonly kind: "closed";
  readonly id: string;
  readonly message: string;
}

/**
 * What answers a call, or a command's acceptance: `{"status", "body"}` as
 * JSON text, as marimo's in-browser host writes it.
 */
export interface Reply {
  readonly kind: "reply";
  readonly id: string;
  readonly reply: string;
}

export interface Failed {
  readonly kind: "failed";
  readonly message: string;
}

export type FromWorker = Event | Subscribed | Closed | Reply | Failed;

/** The side of a worker the page talks to: a `Worker`, or a fake in tests. */
export interface Port {
  postMessage(message: ToWorker): void;
  addEventListener(type: "message", listener: (event: MessageEvent<FromWorker>) => void): void;
  /** Called when the worker's script fails to load or throws. */
  onerror: ((event: ErrorEvent) => void) | null;
  terminate(): void;
}
