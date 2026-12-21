/**
 * The messages between the Studio shell and the dock that frames it in
 * marimo's editor.
 *
 * The shell posts `SHELL_READY` to the page that frames it once it renders.
 * The dock then sends `THEME`, marimo's color scheme, again whenever marimo
 * switches it. The shell asks the dock to close with `CLOSE`, and to load
 * marimo's editor page again with `RELOAD_EDITOR`. Each document remembers its
 * own focus: `FOCUS_STUDIO` asks the shell to take it back, and `FOCUS_EDITOR`
 * asks marimo's page. Each side accepts messages from the other window.
 *
 * A shell document that unloads, such as for a reload, posts `SHELL_LEAVING`.
 * The message can arrive once another document is in the frame, and its
 * source is then no longer the frame's window, so it names the document that
 * left by the `performance.timeOrigin` its `SHELL_READY` gave.
 *
 * @module
 */
import { Schema } from "effect";

export const SHELL_READY = "marimo-studio:shell-ready";
export const SHELL_LEAVING = "marimo-studio:shell-leaving";
export const FOCUS_STUDIO = "marimo-studio:focus-studio";
export const FOCUS_EDITOR = "marimo-studio:focus-editor";
export const CLOSE = "marimo-studio:close";
export const THEME = "marimo-studio:theme";
export const RELOAD_EDITOR = "marimo-studio:reload-editor";

export const ShellReady = Schema.Struct({
  type: Schema.Literal(SHELL_READY),
  document: Schema.Finite,
});
export const ShellLeaving = Schema.Struct({
  type: Schema.Literal(SHELL_LEAVING),
  document: Schema.Finite,
});
export const FocusStudio = Schema.Struct({ type: Schema.Literal(FOCUS_STUDIO) });
export const FocusEditor = Schema.Struct({ type: Schema.Literal(FOCUS_EDITOR) });
export const Close = Schema.Struct({ type: Schema.Literal(CLOSE) });
export const ReloadEditor = Schema.Struct({ type: Schema.Literal(RELOAD_EDITOR) });
export const Theme = Schema.Struct({
  type: Schema.Literal(THEME),
  theme: Schema.Literals(["light", "dark"]),
});
