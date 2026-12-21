import type { ReactNode } from "react";

import { useAtom, useAtomSet } from "@effect/atom-react";
import { ListIcon, PlusIcon } from "lucide-react";
import { useCallback, useMemo, useRef, useState, useSyncExternalStore } from "react";

import * as Layout from "../Layout.ts";
import * as State from "../State.ts";
import { PreviewAbsence } from "./Absence.tsx";
import { buildLabel, usePageProblems } from "./BuildDetails.tsx";
import { useShell } from "./context.ts";
import { LayoutControls } from "./LayoutControls.tsx";
import { NewView } from "./NewView.tsx";
import { EditorBehind, NotebookPane } from "./NotebookPane.tsx";
import { Panes, useGeometry } from "./Panes.tsx";
import { PreviewPane } from "./PreviewPane.tsx";
import { SourcePane, useOpener } from "./SourcePane.tsx";
import { Sources } from "./Sources.tsx";
import { ViewMenu } from "./ViewMenu.tsx";
import { WorkspaceMenu } from "./WorkspaceMenu.tsx";

/** What the workspace is called: its notebook's file, or its folder. */
const workspaceName = (path: string): string => {
  const [folder, file = path] = path.split(/[\\/]/).slice(-2);
  return file === "studio.toml" && folder ? folder : file;
};

// The width up to which Results covers the panes, as sources.css lays it out.
const NARROW = "(max-width: 680px)";
const isNarrow = () => globalThis.matchMedia(NARROW).matches;
const subscribeNarrow = (listener: () => void) => {
  const media = globalThis.matchMedia(NARROW);
  media.addEventListener("change", listener);
  return () => media.removeEventListener("change", listener);
};

/**
 * The layout the shell shows for `workspace` with `view` shown, the surfaces
 * that workspace can show, and the setter that saves the author's next layout.
 */
const useLayout = (workspace: State.Workspace, view: State.View | null) => {
  const shell = useShell();
  const [saved, setLayout] = useAtom(shell.layout);
  const viewShown = view !== null;
  const available = useMemo(() => Layout.available(workspace, viewShown), [workspace, viewShown]);
  return { layout: Layout.restore(saved, available), available, setLayout };
};

/**
 * The Preview of `view`. A link to one of the view's files opens it in Code
 * through `onSource`, and a link to another view shows that view.
 */
const ViewPreview = ({
  records,
  view,
  absence,
  onSource,
  onControls,
}: {
  records: State.State;
  view: State.View;
  absence: ReactNode;
  onSource: () => void;
  onControls: () => void;
}) => {
  const shell = useShell();
  const choose = useAtomSet(shell.chosen);
  const opener = useOpener(records, view.name);
  const showView = useCallback(
    (name: string) => {
      if (name !== view.name && State.views(records).some((item) => item.name === name)) {
        choose(name);
      }
    },
    [choose, records, view.name],
  );
  return (
    <PreviewPane
      records={records}
      view={view}
      absence={absence}
      opener={(location) => {
        const open = opener(location);
        return (
          open &&
          (() => {
            open();
            onSource();
          })
        );
      }}
      onShow={showView}
      onControls={onControls}
    />
  );
};

/** The view's build and whether its page in Preview reports problems. */
const ViewStatus = ({ view, build }: { view: State.View; build: State.BuildStatus }) => (
  <span
    className="studio-visually-hidden"
    data-state={build.kind}
    role="status"
    aria-label="View status"
  >
    {buildLabel(build, view.revision !== null, usePageProblems(view.name))}
  </span>
);

/**
 * The Studio shell of a notebook: the toolbar over its Notebook, Source, and
 * Preview. A notebook without views offers to add its first one, over
 * marimo's editor alone when the workspace links it. The panes stay mounted
 * from the first view to the last, so the editor's frame keeps its page when
 * the first view appears or the last one goes.
 *
 * Once a control changes in Preview, the shell says that marimo's editor
 * shows the control's earlier value and offers to load the editor again:
 * its own Notebook frame, or with `reloadEditor` the editor page around the
 * dock.
 */
export const Studio = ({
  close,
  mark,
  reloadEditor,
  records,
  workspace,
  view,
}: {
  records: State.State;
  close: ReactNode;
  mark: string;
  reloadEditor: (() => void) | null;
  workspace: State.Workspace;
  view: State.View | null;
}) => {
  const shell = useShell();
  const [behind, setBehind] = useState(false);
  const [editorLoads, setEditorLoads] = useState(0);
  const controlsSent = useCallback(() => setBehind(true), []);
  const { layout, available, setLayout } = useLayout(workspace, view);
  const choose = useAtomSet(shell.chosen);
  const [dragging, setDragging] = useState<Layout.Node | null>(null);
  const [creating, setCreating] = useState(false);
  const addView = useRef<HTMLButtonElement>(null);
  const tree = dragging ?? Layout.tree(layout, available);
  const { element, ref, geometry } = useGeometry(tree, layout.compact);
  const revealSource = () => {
    const panes = Layout.available(workspace, true);
    setLayout(
      geometry.compact
        ? Layout.selectCompact(layout, panes, "source")
        : Layout.reveal(layout, panes, "source"),
    );
  };

  const [inspecting, setInspecting] = useState(false);
  const narrow = useSyncExternalStore(subscribeNarrow, isNarrow);
  const showLayout = (next: Layout.Layout) => {
    setLayout(next);
    if (narrow) {
      setInspecting(false);
    }
  };
  const trigger = useRef<HTMLButtonElement>(null);
  const toggle = (
    <button
      type="button"
      ref={trigger}
      className="studio-control studio-source-toggle"
      aria-label="Results"
      title="Results"
      aria-expanded={inspecting}
      aria-controls={inspecting ? "studio-sources" : undefined}
      onClick={() => setInspecting(!inspecting)}
    >
      <ListIcon className="studio-mode-icon" aria-hidden />
      <span>Results</span>
    </button>
  );
  const empty = available.size === 0;
  const add = (
    <button
      ref={addView}
      type="button"
      className={
        view === null ? "studio-control studio-menu-trigger" : "studio-control studio-icon-button"
      }
      aria-label="Add view"
      aria-haspopup="dialog"
      title={view === null ? undefined : "Add view"}
      onClick={() => setCreating(true)}
    >
      <PlusIcon className="studio-mode-icon" aria-hidden />
      {view === null ? <span>Add view</span> : null}
    </button>
  );
  let toolbar;
  if (view === null) {
    toolbar = (
      <header className="studio-toolbar" aria-label="Studio">
        {empty ? <strong className="studio-title">Studio</strong> : add}
        {toggle}
        {close}
      </header>
    );
  } else {
    const build = State.buildStatus(State.build(records, view.name));
    toolbar = (
      <header className="studio-toolbar" aria-label="Studio">
        <div className="studio-title">
          <span className="studio-notebook" title={workspace.notebook}>
            {workspaceName(workspace.notebook)}
          </span>
          <span className="studio-title-separator">/</span>
          <ViewMenu
            records={records}
            shown={view}
            onChoose={choose}
            onNewView={() => setCreating(true)}
          />
          {add}
        </div>
        <LayoutControls
          layout={layout}
          available={available}
          geometry={geometry}
          covered={inspecting && narrow}
          onLayout={showLayout}
        />
        {toggle}
        <WorkspaceMenu
          docked={close !== null}
          layout={layout}
          available={available}
          view={view}
          geometry={geometry}
          onLayout={showLayout}
        />
        <ViewStatus view={view} build={build} />
        {close}
      </header>
    );
  }

  return (
    <>
      {toolbar}
      {empty ? (
        <main className="studio-first-view">
          <img src={mark} alt="" width={56} height={56} />
          <h1>Create your first view</h1>
          <p>A view is a page that uses your notebook’s data, charts, and controls.</p>
          {add}
        </main>
      ) : (
        <Panes
          layout={layout}
          available={available}
          dragging={dragging}
          workspace={{ element, ref }}
          geometry={geometry}
          onLayout={setLayout}
          onDrag={setDragging}
          contents={{
            notebook:
              workspace.editor === null ? null : (
                <NotebookPane
                  key={editorLoads}
                  editor={workspace.editor}
                  behind={behind}
                  onReload={() => {
                    setBehind(false);
                    setEditorLoads((loads) => loads + 1);
                  }}
                />
              ),
            source:
              view === null ? null : (
                <SourcePane records={records} view={view} visible={geometry.panes.has("source")} />
              ),
            preview:
              view === null ? null : (
                <ViewPreview
                  records={records}
                  view={view}
                  // The open panel offers the same action.
                  absence={
                    inspecting ? null : <PreviewAbsence workspace={workspace} view={view.name} />
                  }
                  onSource={revealSource}
                  onControls={controlsSent}
                />
              ),
          }}
        />
      )}
      {inspecting ? (
        <Sources
          workspace={workspace}
          view={view?.name}
          onClose={() => {
            setInspecting(false);
            trigger.current?.focus();
          }}
        />
      ) : null}
      {behind && reloadEditor !== null ? (
        <EditorBehind label="Reload editor" reload={reloadEditor} />
      ) : null}
      <NewView
        open={creating}
        firstView={view === null}
        workspace={workspace}
        onCancel={() => {
          setCreating(false);
          addView.current?.focus();
        }}
        onCreated={(created) => {
          setCreating(false);
          choose(created.name);
          revealSource();
        }}
      />
    </>
  );
};
