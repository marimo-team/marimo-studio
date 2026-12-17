/**
 * The messages between the Studio shell and the dock that frames it in
 * marimo's editor.
 *
 * The shell posts `SHELL_READY` to the page that frames it once it renders.
 * The dock then sends `THEME`, marimo's color scheme, again whenever marimo
 * switches it. The shell asks the dock to close with `CLOSE`. Each side
 * accepts messages from the other window.
 *
 * @module
 */
import { Schema } from "effect";

export const SHELL_READY = "marimo-studio:shell-ready";
export const CLOSE = "marimo-studio:close";
export const THEME = "marimo-studio:theme";

export const ShellReady = Schema.Struct({ type: Schema.Literal(SHELL_READY) });
export const Close = Schema.Struct({ type: Schema.Literal(CLOSE) });
export const Theme = Schema.Struct({
  type: Schema.Literal(THEME),
  theme: Schema.Literals(["light", "dark"]),
});
