import { useAtomValue } from "@effect/atom-react";
import { Option, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { XIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { StudioBrand, StudioTheme } from "./theme.tsx";

import * as Commands from "../Commands.ts";
import * as DockMessages from "../DockMessages.ts";
import { describeCause, isUnauthorized } from "../errors.ts";
import { useShell } from "./context.ts";
import { Studio } from "./Studio.tsx";
import { StudioThemeProvider, useSystemStudioTheme } from "./theme.tsx";

/** What the shell document reports as `<html data-marimo-studio-state>`. */
type DocumentState = "loading" | "ready" | "reconnecting" | "session-ended" | "error";

const isFocusStudio = Schema.is(DockMessages.FocusStudio);
const decodeTheme = Schema.decodeUnknownOption(DockMessages.Theme);

const closeDock = () => {
  const message: typeof DockMessages.Close.Type = { type: DockMessages.CLOSE };
  globalThis.parent.postMessage(message, "*");
};

const focusEditor = () => {
  const message: typeof DockMessages.FocusEditor.Type = { type: DockMessages.FOCUS_EDITOR };
  globalThis.parent.postMessage(message, "*");
};

const reloadEditor = () => {
  const message: typeof DockMessages.ReloadEditor.Type = { type: DockMessages.RELOAD_EDITOR };
  globalThis.parent.postMessage(message, "*");
};

/** The editor sets the shell's theme when it hosts Studio in the dock. */
const useDock = (loaded: boolean) => {
  const closeButton = useRef<HTMLButtonElement>(null);
  const [theme, setTheme] = useState<StudioTheme | null>(null);
  useEffect(() => {
    const parent = globalThis.parent;
    let last: HTMLElement | null = null;
    const remember = (event: FocusEvent) => {
      if (event.target instanceof HTMLElement && event.target !== closeButton.current) {
        last = event.target;
      }
    };
    const follow = (event: MessageEvent) => {
      if (event.source !== parent) {
        return;
      }
      if (isFocusStudio(event.data) && document.hasFocus()) {
        last?.focus({ preventScroll: true });
        if (document.activeElement === document.body) {
          const start =
            document.querySelector<HTMLElement>(".studio-first-view button") ??
            document.querySelector<HTMLElement>(".studio-toolbar :is(summary, select, button)");
          start?.focus();
        }
      }
      const docked = decodeTheme(event.data);
      if (Option.isSome(docked)) {
        setTheme(docked.value.theme);
      }
    };
    globalThis.addEventListener("message", follow);
    document.addEventListener("focusin", remember);
    if (loaded && parent !== globalThis.window) {
      const ready: typeof DockMessages.ShellReady.Type = {
        type: DockMessages.SHELL_READY,
        document: globalThis.performance.timeOrigin,
      };
      // The shell's frame ancestors are only Studio's own pages and marimo's
      // editor, and the message carries nothing else.
      parent.postMessage(ready, "*");
    }
    return () => {
      globalThis.removeEventListener("message", follow);
      document.removeEventListener("focusin", remember);
    };
  }, [loaded]);
  useEffect(() => {
    const leave = (event: PageTransitionEvent) => {
      // A browser that keeps the editor's page for Back keeps its shell too.
      if (!event.persisted && globalThis.parent !== globalThis.window) {
        const leaving: typeof DockMessages.ShellLeaving.Type = {
          type: DockMessages.SHELL_LEAVING,
          document: globalThis.performance.timeOrigin,
        };
        globalThis.parent.postMessage(leaving, "*");
      }
    };
    globalThis.addEventListener("pagehide", leave);
    return () => globalThis.removeEventListener("pagehide", leave);
  }, []);
  useEffect(() => {
    if (theme === null) {
      return;
    }
    const unbind = Commands.listen({ toggleStudio: closeDock, switchFocus: focusEditor });
    const escape = (event: KeyboardEvent) => {
      if (
        event.key === "Escape" &&
        !event.defaultPrevented &&
        !event.isComposing &&
        !(
          event.target instanceof Element &&
          event.target.closest("dialog, input, textarea, select, [contenteditable]")
        )
      ) {
        closeDock();
      }
    };
    globalThis.addEventListener("keydown", escape);
    return () => {
      unbind();
      globalThis.removeEventListener("keydown", escape);
    };
  }, [theme]);
  return { theme, closeButton };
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

  const { theme: dock, closeButton } = useDock(state !== "loading");
  const theme = dock ?? system;
  const close =
    dock === null ? null : (
      <button
        type="button"
        className="studio-control studio-icon-button"
        ref={closeButton}
        aria-label="Close Studio"
        title={Commands.dockHint}
        onClick={closeDock}
      >
        <XIcon className="studio-control-icon" aria-hidden />
      </button>
    );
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
        <Studio
          mark={brand.marks[theme]}
          close={close}
          reloadEditor={dock === null ? null : reloadEditor}
          records={records}
          workspace={records.workspace}
          view={view}
        />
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
        {close && (ended || !records?.workspace) ? (
          <header className="studio-toolbar" aria-label="Studio">
            {close}
          </header>
        ) : null}
        {body}
      </div>
    </StudioThemeProvider>
  );
};
