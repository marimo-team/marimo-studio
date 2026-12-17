/**
 * The messages between the Studio shell and the dock that frames it in
 * marimo's editor.
 *
 * The shell posts `SHELL_READY` to the page that frames it once it renders.
 * The dock then sends `THEME`, marimo's color scheme, again whenever marimo
 * switches it, and answers a person's Add view with `ADD_VIEW`, which opens
 * the shell's New view dialog. The shell answers `ADD_VIEW` with
 * `NEW_VIEW_OPENED`. Until then the dock sends `ADD_VIEW` again after each
 * `SHELL_READY`, so a shell that reloads still opens the dialog. Each side
 * accepts a message only from the other's window.
 *
 * @module
 */
import { Schema } from "effect";

export const SHELL_READY = "marimo-studio:shell-ready";
export const ADD_VIEW = "marimo-studio:add-view";
export const THEME = "marimo-studio:theme";
export const NEW_VIEW_OPENED = "marimo-studio:new-view-opened";

export const ShellReady = Schema.Struct({ type: Schema.Literal(SHELL_READY) });
export const AddView = Schema.Struct({ type: Schema.Literal(ADD_VIEW) });
export const NewViewOpened = Schema.Struct({ type: Schema.Literal(NEW_VIEW_OPENED) });
export const Theme = Schema.Struct({
  type: Schema.Literal(THEME),
  theme: Schema.Literals(["light", "dark"]),
});
