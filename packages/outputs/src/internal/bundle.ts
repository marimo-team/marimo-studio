/**
 * The boundary between the `marimo` adapter and the renderer bundle that
 * `scripts/build.ts` builds from marimo's frontend.
 *
 * The bundle is a separate chunk set. It shares no module with the page
 * runtime, so this boundary carries plain values and promises only.
 *
 * @module
 */
import type * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import type { WidgetMessage, WidgetRequest } from "@marimo-studio/protocol/experimental/Widgets";

export type Media = OutputRenderer.Media;
export type Request = typeof WidgetRequest.Type;
export type ControlValues = Extract<Request, { readonly kind: "set_values" }>["values"];
/** A notification from the runtime's widgets, as the runtime sent it. */
export type Notification = (typeof WidgetMessage.Type)["message"];

/** Where marimo's plugins send control values, model messages, and function calls. */
export interface Client {
  /**
   * Hand `request` to the runtime. `key` identifies the request: an `invoke`
   * passes its function call id, which the result names, and the adapter
   * draws a key for any other request. Rejects when the request does not
   * reach the runtime. `previous` holds control values before the input event.
   */
  readonly send: (request: Request, key?: string, previous?: ControlValues) => Promise<void>;
  /** The page whose theme an embedded output follows. */
  readonly themeDocument?: Document | undefined;
}

/** How the adapter feeds marimo's registries while the bundle is connected. */
export interface Session {
  /** Apply a control value, a removal of a cell's controls, or a model message to marimo's registries. */
  readonly apply: (notification: Notification) => Promise<void>;
  /** Settle the function call `callId` with the runtime's `function-call-result`. */
  readonly resolve: (callId: string, result: Notification) => void;
  /** Reject outstanding function calls when their send permission changes. */
  readonly rejectCalls: () => void;
  /**
   * Forget the controls and models of the runtime the registries followed,
   * and fail its pending function calls.
   */
  readonly clear: () => void;
  /** Mount every rendered view afresh after the registries are hydrated. */
  readonly refresh: () => void;
  /** Remove the client. Sends after this reject. */
  readonly disconnect: () => void;
}

/** Media rendered into one root. */
export interface View {
  /** Render `media` in place of the current media. */
  readonly update: (media: Media) => void;
  /** Unmount the React tree and drop the control registrations it made. */
  readonly unmount: () => void;
}

/** A loaded bundle and the stylesheet that every rendered root adopts. */
export interface Loaded {
  readonly bundle: Bundle;
  readonly sheet: CSSStyleSheet;
}

/** What the renderer bundle exports. */
export interface Bundle {
  /** Install `client` as marimo's request client, and return the session that feeds its registries. */
  readonly connect: (client: Client) => Session;
  /** Render `media` into `root` with marimo's `OutputRenderer`. */
  readonly render: (root: ShadowRoot, media: Media) => View;
}

export const READY = "marimo-studio-renderer-ready";
export const ENTRY_ATTRIBUTE = "data-marimo-studio-renderer-entry";
