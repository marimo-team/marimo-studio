import { useAtomSet, useAtomValue } from "@effect/atom-react";
import { Option, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { useEffect, useState } from "react";

import type { StudioBrand, StudioTheme } from "./theme.tsx";

import * as DockMessages from "../DockMessages.ts";
import { describeCause, isUnauthorized } from "../errors.ts";
import { useShell } from "./context.ts";
import { Studio } from "./Studio.tsx";
import { StudioThemeProvider, useSystemStudioTheme } from "./theme.tsx";

/** What the shell document reports as `<html data-marimo-studio-state>`. */
type DocumentState = "loading" | "ready" | "reconnecting" | "session-ended" | "error";

const decodeAddView = Schema.decodeUnknownOption(DockMessages.AddView);
const decodeTheme = Schema.decodeUnknownOption(DockMessages.Theme);

/**
 * Follow the dock that frames the shell in marimo's editor: say the shell
 * is ready, take marimo's color scheme, and open the New view dialog when
 * the dock asks, saying it did. Answers the dock's color scheme, or null outside the dock.
 */
const useDock = (): StudioTheme | null => {
  const shell = useShell();
  const create = useAtomSet(shell.creating);
  const [theme, setTheme] = useState<StudioTheme | null>(null);
  useEffect(() => {
    const parent = globalThis.parent;
    const follow = (event: MessageEvent) => {
      if (event.source !== parent) {
        return;
      }
      if (Option.isSome(decodeAddView(event.data))) {
        create(true);
        const opened: typeof DockMessages.NewViewOpened.Type = {
          type: DockMessages.NEW_VIEW_OPENED,
        };
        parent.postMessage(opened, "*");
      }
      const docked = decodeTheme(event.data);
      if (Option.isSome(docked)) {
        setTheme(docked.value.theme);
      }
    };
    globalThis.addEventListener("message", follow);
    if (parent !== globalThis.window) {
      const ready: typeof DockMessages.ShellReady.Type = { type: DockMessages.SHELL_READY };
      // The shell's frame ancestors are only Studio's own pages and marimo's
      // editor, and the message carries nothing else.
      parent.postMessage(ready, "*");
    }
    return () => globalThis.removeEventListener("message", follow);
  }, [create]);
  return theme;
};

const Mark = ({ brand }: { brand: StudioBrand }) => (
  <picture>
    <source srcSet={brand.marks.dark} media="(prefers-color-scheme: dark)" />
    <img src={brand.marks.light} alt="" width={48} height={48} />
  </picture>
);

/**
 * The Studio shell: the notebook's views once the workspace stream has sent
 * its snapshot. While the stream reconnects the shell keeps the last state
 * and says so. A session that ended explains how to open Studio again.
 */
export const App = ({ brand }: { brand: StudioBrand }) => {
  const shell = useShell();
  const system = useSystemStudioTheme();
  const theme = useDock() ?? system;
  const result = useAtomValue(shell.state);
  const shown = useAtomValue(shell.shown);
  const failed = AsyncResult.isFailure(result) && !result.waiting;
  const ended = failed && isUnauthorized(result.cause);
  let state: DocumentState = "loading";
  if (ended) {
    state = "session-ended";
  } else if (failed) {
    state = "error";
  } else if (AsyncResult.isSuccess(result)) {
    state = result.waiting ? "reconnecting" : "ready";
  } else if (AsyncResult.isFailure(result) && result.previousSuccess._tag === "Some") {
    state = "reconnecting";
  }

  useEffect(() => {
    document.documentElement.dataset.marimoStudioState = state;
  }, [state]);

  const records = AsyncResult.getOrElse(result, () => null);
  const view = AsyncResult.getOrElse(shown, () => null);

  let body;
  if (ended) {
    body = (
      <main className="studio-opening" role="alert">
        <Mark brand={brand} />
        <strong>Your Studio session ended</strong>
        <p>
          Run <code>marimo-studio open</code> in your terminal and open the Studio link it prints.
        </p>
      </main>
    );
  } else if (failed && records === null) {
    body = (
      <main className="studio-startup-error" role="alert">
        <strong>Studio could not open</strong>
        <p>{describeCause(result.cause)}</p>
        <button type="button" onClick={() => globalThis.location.reload()}>
          Reload Studio
        </button>
      </main>
    );
  } else if (records === null || records.workspace === null) {
    body = (
      <main className="studio-opening" role="status">
        <Mark brand={brand} />
        <span>Opening Studio</span>
      </main>
    );
  } else {
    body = (
      <>
        <Studio records={records} workspace={records.workspace} view={view} />
        {state === "reconnecting" || failed ? (
          <p className="studio-connection" data-state={state} role="status">
            {failed
              ? `Studio stopped following the notebook: ${describeCause(result.cause)}`
              : "Reconnecting to Studio…"}
          </p>
        ) : null}
      </>
    );
  }

  return (
    <StudioThemeProvider theme={theme}>
      <div
        className={view === null && records?.workspace ? "studio studio-empty" : "studio"}
        data-mode={records?.workspace ? undefined : "opening"}
        data-theme={theme}
      >
        {body}
      </div>
    </StudioThemeProvider>
  );
};
