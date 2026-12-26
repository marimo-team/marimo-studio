import type { ReactNode } from "react";

import { useAtom, useAtomSet, useAtomValue } from "@effect/atom-react";
import { AsyncResult } from "effect/reactivity";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";

import type { Opener } from "./Diagnostic.tsx";
import type { SourceEditorHandle } from "./SourceEditor.tsx";

import * as Document from "../Document.ts";
import * as State from "../State.ts";
import { Address } from "../Workspace.ts";
import { BuildDetails } from "./BuildDetails.tsx";
import { useShell } from "./context.ts";
import { DiagnosticLocation } from "./Diagnostic.tsx";
import { SourceConflict } from "./SourceConflict.tsx";

// CodeMirror and its languages load with the first document the pane opens,
// so the shell's first load stays small.
const SourceEditor = lazy(async () => ({
  default: (await import("./SourceEditor.tsx")).SourceEditor,
}));

const STATUS_LABELS = {
  loading: "Loading",
  "not-opened": "Not opened",
  unavailable: "Unavailable",
  saved: "Saved",
  unsaved: "Unsaved",
  saving: "Saving…",
  external: "Updated from disk",
  conflict: "Conflict",
  "not-saved": "Not saved",
  stale: "Not up to date",
} as const satisfies Record<Document.Status, string>;

/** The statuses that follow a failed read or write. */
const RETRIED: ReadonlySet<Document.Status> = new Set(["not-opened", "not-saved", "stale"]);

/** The width in pixels that fades at the end of the tabs. */
const TAB_END_GUTTER = 20;

const revealTab = (tab: HTMLElement): void => {
  const scroller = tab.parentElement;
  if (!scroller) {
    return;
  }
  const bounds = tab.getBoundingClientRect();
  const visible = scroller.getBoundingClientRect();
  if (bounds.left < visible.left) {
    scroller.scrollLeft += bounds.left - visible.left;
  } else if (bounds.right > visible.right - TAB_END_GUTTER) {
    scroller.scrollLeft += bounds.right - visible.right + TAB_END_GUTTER;
  }
};

const tabFor = (paths: ReadonlyArray<string>, current: string, key: string): string | undefined => {
  const index = paths.indexOf(current);
  if (index < 0) {
    return undefined;
  }
  switch (key) {
    case "ArrowLeft":
      return paths[(index - 1 + paths.length) % paths.length];
    case "ArrowRight":
      return paths[(index + 1) % paths.length];
    case "Home":
      return paths[0];
    case "End":
      return paths.at(-1);
    default:
      return undefined;
  }
};

let visits = 0;

/**
 * Open a place in view `view`'s source: show its document in the Source
 * pane and move the editor's cursor to its line and column.
 */
export const useOpener = (records: State.State, view: string): Opener => {
  const shell = useShell();
  const choose = useAtomSet(shell.tab(view));
  const reveal = useAtomSet(shell.reveal(view));
  const documents = State.sourceDocuments(records, view, useAtomValue(shell.held(view)));
  return (location) =>
    documents.some(({ path }) => path === location.path)
      ? () => {
          choose(location.path);
          visits += 1;
          reveal({ ...location, visit: visits });
        }
      : undefined;
};

const SourceDiagnostic = ({
  diagnostic,
  opener,
}: {
  diagnostic: State.Diagnostic;
  opener: Opener;
}) => (
  <div
    className="studio-source-diagnostic"
    data-severity={diagnostic.severity}
    role={diagnostic.severity === "error" ? "alert" : "status"}
  >
    <span>{diagnostic.message}</span>
    {diagnostic.source ? <DiagnosticLocation source={diagnostic.source} opener={opener} /> : null}
    {diagnostic.hint ? <small>{diagnostic.hint}</small> : null}
  </div>
);

/** The document's status in the Source header, with Retry after a failed read or write. */
const DocumentStatus = ({ model, onRetry }: { model: Document.Model; onRetry: () => void }) => {
  const status = Document.status(model);
  return (
    <>
      <span
        className="studio-source-status"
        data-state={status}
        role="status"
        aria-label="Source document status"
      >
        {STATUS_LABELS[status]}
      </span>
      {RETRIED.has(status) ? (
        <button type="button" className="studio-control studio-source-retry" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </>
  );
};

interface Tabs {
  readonly documents: ReadonlyArray<State.Document>;
  /** Whether the document's file left the workspace while the author held a draft of it. */
  readonly removed: (path: string) => boolean;
  readonly active: State.Document | undefined;
  readonly status: State.BuildStatus;
  readonly choose: (path: string) => void;
  readonly focusEditor: () => void;
  readonly retry: () => void;
}

/** The Source header: a tab per document, the open document's status, and the build. */
const Header = ({
  tabs,
  view,
  model,
}: {
  tabs: Tabs;
  view: State.View;
  model: Document.Model | null;
}) => {
  const elements = useRef(new Map<string, HTMLButtonElement>());
  const activePath = tabs.active?.path;
  useEffect(() => {
    if (activePath === undefined) {
      return;
    }
    const frame = globalThis.requestAnimationFrame(() => {
      const tab = elements.current.get(activePath);
      if (tab) {
        revealTab(tab);
      }
    });
    return () => globalThis.cancelAnimationFrame(frame);
  }, [activePath]);
  const paths = tabs.documents.map((document) => document.path);
  return (
    <header className="studio-pane-header studio-source-header">
      <div className="studio-source-header-row">
        <div className="studio-source-tabs" role="tablist" aria-label="View source files">
          {tabs.documents.map((document, index) => {
            const selected = document.path === activePath;
            const [diagnostic] = State.diagnostics(tabs.status, document.path);
            const removed = tabs.removed(document.path);
            const descriptions = [
              removed ? "Removed from disk" : null,
              diagnostic
                ? `${diagnostic.severity === "error" ? "Error" : "Warning"}: ${diagnostic.message}`
                : null,
              document.access === "read" ? "Read-only" : null,
            ].filter((description) => description !== null);
            const descriptionId = `studio-source-tab-${index}-description`;
            return (
              <button
                key={document.id}
                ref={(element) => {
                  if (element) {
                    elements.current.set(document.path, element);
                  } else {
                    elements.current.delete(document.path);
                  }
                }}
                id={`studio-source-tab-${index}`}
                type="button"
                className="studio-control"
                role="tab"
                data-access={document.access}
                data-diagnostic={diagnostic?.severity}
                data-removed={removed || undefined}
                aria-selected={selected}
                aria-controls="studio-source-editor-panel"
                aria-label={
                  document.label && document.label !== document.path
                    ? `${document.label}, ${document.path}`
                    : document.path
                }
                aria-describedby={descriptions.length > 0 ? descriptionId : undefined}
                tabIndex={selected ? 0 : -1}
                title={document.path}
                onClick={() => tabs.choose(document.path)}
                onKeyDown={(event) => {
                  if (selected && event.key === "Tab" && !event.shiftKey) {
                    event.preventDefault();
                    tabs.focusEditor();
                    return;
                  }
                  const next = tabFor(paths, document.path, event.key);
                  if (next === undefined) {
                    return;
                  }
                  event.preventDefault();
                  tabs.choose(next);
                  elements.current.get(next)?.focus();
                }}
              >
                <span>{document.label ?? document.path}</span>
                {document.access === "read" ? (
                  <span className="studio-source-readonly" aria-hidden="true">
                    Read-only
                  </span>
                ) : null}
                {descriptions.length > 0 ? (
                  <span id={descriptionId} className="studio-visually-hidden">
                    {descriptions.join(". ")}
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>
        <div className="studio-source-meta">
          {model === null ? (
            <span
              className="studio-source-status"
              role="status"
              aria-label="Source document status"
            >
              {tabs.documents.length === 0 ? "No source documents" : STATUS_LABELS.loading}
            </span>
          ) : (
            <DocumentStatus model={model} onRetry={tabs.retry} />
          )}
          <BuildDetails view={view} status={tabs.status} />
        </div>
      </div>
    </header>
  );
};

/** The open document: the Source header with its status, its conflict, and its editor. */
const OpenDocument = ({
  tabs,
  view,
  address,
  document,
  visible,
  diagnostic,
}: {
  tabs: Tabs;
  view: State.View;
  address: Address;
  document: State.Document;
  visible: boolean;
  diagnostic: ReactNode;
}) => {
  const shell = useShell();
  const loaded = useAtomValue(shell.document(address));
  const editor = useRef<SourceEditorHandle | null>(null);
  const [mounted, setMounted] = useState<SourceEditorHandle | null>(null);
  const attach = useCallback((handle: SourceEditorHandle | null) => {
    editor.current = handle;
    setMounted(handle);
  }, []);
  const [reveal, setReveal] = useAtom(shell.reveal(view.name));
  const model = AsyncResult.isSuccess(loaded) ? loaded.value.handle : null;
  const state = AsyncResult.isSuccess(loaded) ? loaded.value.model : Document.Model.Loading();
  // The editor loads on demand, so a place chosen before it mounts waits for
  // it. While a file loads, `mounted` can still hold the editor that just left.
  useEffect(() => {
    if (
      reveal === null ||
      reveal.path !== document.path ||
      mounted === null ||
      mounted !== editor.current
    ) {
      return;
    }
    mounted.reveal(reveal.line, reveal.column);
    setReveal(null);
  }, [document.path, mounted, reveal, setReveal]);
  // As in marimo, the shortcut saves wherever the focus is, and never opens
  // the browser's own dialog.
  useEffect(() => {
    const save = (event: KeyboardEvent) => {
      if (
        (event.metaKey || event.ctrlKey) &&
        !event.shiftKey &&
        !event.altKey &&
        event.key.toLowerCase() === "s"
      ) {
        event.preventDefault();
        model?.save();
      }
    };
    globalThis.addEventListener("keydown", save);
    return () => globalThis.removeEventListener("keydown", save);
  }, [model]);
  const tabId = `studio-source-tab-${tabs.documents.indexOf(document)}`;
  const focusEditor = () => editor.current?.focus();
  const failure = Document.failureOf(state);
  const withEditor: Tabs = {
    ...tabs,
    focusEditor,
    retry: () => {
      model?.retry();
      focusEditor();
    },
  };
  return (
    <>
      <Header tabs={withEditor} view={view} model={state} />
      {failure?.refused ? (
        <div className="studio-source-diagnostic" data-severity="error" role="alert">
          {failure.message}
        </div>
      ) : null}
      {diagnostic}
      {model !== null && state._tag === "Open" && state.phase._tag === "Conflict" ? (
        <SourceConflict
          current={state.phase.current}
          draft={state.draft}
          name={document.path}
          onTakeSaved={model.takeSaved}
          onOverwrite={state.access === "edit" ? model.overwrite : undefined}
        />
      ) : null}
      <div className="studio-pane-content studio-source-content">
        {model !== null && state._tag === "Open" ? (
          <div
            id="studio-source-editor-panel"
            className="studio-source-editor"
            role="tabpanel"
            aria-labelledby={tabId}
          >
            <Suspense fallback={<div className="studio-source-loading">Opening editor</div>}>
              <SourceEditor
                ref={attach}
                active={visible}
                documentId={`${address.view}:${address.path}`}
                incarnation={0}
                label={`${document.path} source`}
                language={document.language}
                readOnly={state.access === "read"}
                replacementVersion={state.replaced}
                value={state.draft}
                onChange={model.edit}
              />
            </Suspense>
          </div>
        ) : null}
        {state._tag === "Loading" || state._tag === "Unavailable" ? (
          <div className="studio-source-loading" role="status">
            {state._tag === "Unavailable" ? state.message : `Loading ${document.path}`}
          </div>
        ) : null}
      </div>
    </>
  );
};

/**
 * A view's source documents as tabs, the open document in CodeMirror, and
 * the view's build with the diagnostics a failed build reported.
 */
export const SourcePane = ({
  records,
  view,
  visible,
}: {
  records: State.State;
  view: State.View;
  visible: boolean;
}) => {
  const shell = useShell();
  const documents = State.sourceDocuments(records, view.name, useAtomValue(shell.held(view.name)));
  const listed = new Set<string>(State.documents(records, view.name).map(({ path }) => path));
  const [chosen, choose] = useAtom(shell.tab(view.name));
  const opener = useOpener(records, view.name);
  const active =
    documents.find((document) => document.path === chosen) ?? State.firstDocument(documents);
  const status = State.buildStatus(State.build(records, view.name));
  const [diagnostic] =
    active === undefined ? State.diagnostics(status) : State.diagnostics(status, active.path);
  const shown = diagnostic ?? State.diagnostics(status)[0];
  const tabs: Tabs = {
    documents,
    removed: (path) => !listed.has(path),
    active,
    status,
    choose,
    focusEditor: () => undefined,
    retry: () => undefined,
  };
  const banner = shown ? <SourceDiagnostic diagnostic={shown} opener={opener} /> : null;
  if (active === undefined) {
    return (
      <>
        <Header tabs={tabs} view={view} model={null} />
        {banner}
        <div className="studio-pane-content studio-source-content">
          <div className="studio-source-loading" role="status">
            This view has no source files to edit.
          </div>
        </div>
      </>
    );
  }
  return (
    <OpenDocument
      tabs={tabs}
      view={view}
      address={new Address({ view: view.name, path: active.path })}
      document={active}
      visible={visible}
      diagnostic={banner}
    />
  );
};
