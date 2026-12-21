/**
 * The attributes on a view's entry document, on `<html>`, that say which
 * notebooks its page reads and where each one answers.
 *
 * The page reads them before it loads a host, so this module holds no
 * schema: importing one would put it in every page's first load.
 *
 * @module
 */

/**
 * On a served view's entry document, the view's root, `/<view>/`, relative
 * to the document. The view's Studio API and its event stream answer below it.
 */
export const ROOT = "data-marimo-studio-root";

/**
 * Headers every request a page sends to Studio carries, as a JSON object by
 * header name, such as `{"Marimo-Server-Token":"…"}`. Present when Studio
 * serves on the origin of a server that refuses a request without them.
 * The Studio shell's document carries it too.
 */
export const HEADERS = "data-marimo-studio-headers";

/** Parse the `HEADERS` attribute Studio wrote on `element`, or none without it. */
export const headersOf = (element: Element): Readonly<Record<string, string>> => {
  const parsed: unknown = JSON.parse(element.getAttribute(HEADERS) ?? "{}");
  return typeof parsed !== "object" || parsed === null
    ? {}
    : Object.fromEntries(
        Object.entries(parsed).filter(
          (entry): entry is [string, string] => typeof entry[1] === "string",
        ),
      );
};

/**
 * The notebooks the page reads, as a JSON object by source name, with the
 * empty name for the notebook the view sits beside. Each entry may hold:
 *
 * - `values`: the variable each value `view.toml` declares reads, by value
 *   name, such as `{"order-counts":"orders"}`. A page element that shows a
 *   declared value follows that variable's record.
 * - `cells`: the names of the cells whose results the page shows, such as
 *   `["summary"]`: those its elements show and those `view.toml` lists. Absent
 *   when it shows every cell.
 * - `code`: `true` when the page shows tracebacks.
 * - `snapshot`: the URL of the notebook's marimo-export recording, relative to
 *   the document, which an exported page reads.
 * - `browser`: the URL of the `Browser` module's `Configuration`, relative to
 *   the document, which the `browser` host runs the notebook from.
 *
 * A notebook with neither URL runs behind the gateway, and a named one answers
 * below `sources/<name>/` at the view's root.
 */
export const SOURCES = "data-marimo-studio-sources";

/** The entries of `SOURCES`, for a document that has no such attribute. */
export const DEFAULT_SOURCES = '{"":{}}';

/**
 * The `type` of the message a served view's page in a frame posts to the
 * window that frames it after the page's module scripts run. `revision`
 * identifies the document the gateway served. `view` names the last
 * segment of its root. The Studio shell follows it, so a link
 * inside Preview from one view's page to another switches the shell to that
 * view.
 */
export const VIEW_SHOWN = "marimo.studio.view-shown";

export interface ViewShown {
  readonly type: typeof VIEW_SHOWN;
  readonly view: string;
  readonly revision: string;
}

/**
 * The `type` of the message the Studio shell posts to a view's page once the
 * page's frame is the one on screen. The page saves its scroll position for
 * the next revision's frame from then on. A frame that loads behind the
 * visible one receives no message.
 */
export const FRAME_SHOWN = "marimo.studio.frame-shown";

export interface FrameShown {
  readonly type: typeof FRAME_SHOWN;
}

/**
 * The `type` of the message a served view's page in a frame posts to the
 * window that frames it each time a control value it sent reaches the view's
 * own notebook. marimo tells no other client about that value, so a marimo
 * editor open on the same notebook keeps showing the control's earlier
 * value until it reloads. The Studio shell follows it to say so.
 */
export const CONTROLS_SENT = "marimo.studio.controls-sent";

export interface ControlsSent {
  readonly type: typeof CONTROLS_SENT;
}

/**
 * The `type` of the message a view's page posts to the Studio shell for each
 * of the dock's shortcuts, `Shortcuts`, that a person presses in it and nothing
 * on the page handled. It does so once the shell said its frame is on screen.
 * The shell acts on the shortcut as if it had been pressed there.
 */
export const SHORTCUT = "marimo.studio.shortcut";

export interface Shortcut {
  readonly type: typeof SHORTCUT;
  /** The key pressed with Ctrl. */
  readonly key: string;
}

/**
 * The `type` of the message a view's page posts to the Studio shell once the
 * shell said its frame is on screen, and again each time the page's
 * problems change. `diagnostics` holds what `marimoStudio.diagnostics()`
 * returns, so Preview can say what the page cannot show and why.
 */
export const PAGE_DIAGNOSTICS = "marimo.studio.page-diagnostics";

export interface PageDiagnostic {
  readonly code: string;
  readonly message: string;
  readonly hint?: string | undefined;
  readonly severity: "error" | "warning";
  readonly scope: "runtime" | "page" | "cell" | "output" | "value";
  readonly source?: string | undefined;
  readonly target?: string | undefined;
  readonly location?:
    | { readonly url: string; readonly line: number; readonly column: number }
    | undefined;
}

export interface PageDiagnostics {
  readonly type: typeof PAGE_DIAGNOSTICS;
  readonly revision: string;
  readonly diagnostics: ReadonlyArray<PageDiagnostic>;
}
