import type { ReactNode } from "react";

import { useAtom, useAtomSet, useAtomValue } from "@effect/atom-react";
import { DatabaseIcon, PlusIcon } from "lucide-react";
import { useCallback, useMemo, useRef, useState } from "react";

import * as Layout from "../Layout.ts";
import * as State from "../State.ts";
import { buildLabel } from "./BuildDetails.tsx";
import { useShell } from "./context.ts";
import { LayoutControls } from "./LayoutControls.tsx";
import { NewView } from "./NewView.tsx";
import { EditorBehind, NotebookPane } from "./NotebookPane.tsx";
import { Panes, useGeometry } from "./Panes.tsx";
import { PreviewPane } from "./PreviewPane.tsx";
import { SourcePane, useOpenLocation } from "./SourcePane.tsx";
import { Sources } from "./Sources.tsx";
import { ViewMenu } from "./ViewMenu.tsx";
import { WorkspaceMenu } from "./WorkspaceMenu.tsx";

/** The notebook's file name, from the path the workspace names. */
const notebookName = (path: string): string => path.split(/[\\/]/).at(-1) ?? path;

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
 * The Preview of `view`. A link to one of the view's files opens it in Source
 * through `onSource`, and a link to another view shows that view.
 */
const ViewPreview = ({
  records,
  view,
  onSource,
  onControls,
}: {
  records: State.State;
  view: State.View;
  onSource: () => void;
  onControls: () => void;
}) => {
  const shell = useShell();
  const choose = useAtomSet(shell.chosen);
  const openLocation = useOpenLocation(view.name);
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
      onOpen={(location) => {
        openLocation(location);
        onSource();
      }}
      onShow={showView}
      onControls={onControls}
    />
  );
};

/**
 * The view's build, what the notice of the page on screen in Preview says,
 * and how many other problems that page reports.
 */
const ViewStatus = ({ view, build }: { view: State.View; build: State.BuildStatus }) => {
  const shell = useShell();
  const reported = useAtomValue(shell.page(view.name));
  const notices = reported.filter(({ scope }) => scope === "runtime");
  const problems = reported.length - notices.length;
  const page = [
    ...notices.map(({ message }) => message),
    ...(problems === 0
      ? []
      : [`The page reports ${problems} ${problems === 1 ? "problem" : "problems"}`]),
  ]
    .map((part) => `. ${part.replace(/\.$/, "")}`)
    .join("");
  return (
    <span
      className="studio-visually-hidden"
      data-state={build.kind}
      role="status"
      aria-label="View status"
    >
      {buildLabel(build, view.revision !== null, reported.length)}
      {page}
    </span>
  );
};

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
  reloadEditor,
  mark,
  records,
  workspace,
  view,
}: {
  records: State.State;
  close: ReactNode;
  reloadEditor: (() => void) | null;
  mark: string;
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

  const site = notebookName(workspace.notebook) === "studio.toml";
  const [inspecting, setInspecting] = useState(() => site && window.innerWidth >= 1200);
  const trigger = useRef<HTMLButtonElement>(null);
  const toggle = (
    <button
      type="button"
      ref={trigger}
      className="studio-control studio-source-toggle"
      aria-label="Sources"
      title="Sources"
      aria-expanded={inspecting}
      aria-controls={inspecting ? "studio-sources" : undefined}
      onClick={() => setInspecting(!inspecting)}
    >
      <DatabaseIcon className="studio-mode-icon" aria-hidden />
      <span>Sources</span>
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
            {site ? workspace.notebook.split(/[\\/]/).at(-2) : notebookName(workspace.notebook)}
          </span>
          <span className="studio-title-separator">/</span>
          {site ? (
            <select
              aria-label="Page"
              className="studio-control studio-page-select"
              value={view.name}
              onChange={(event) => choose(event.target.value)}
            >
              {State.views(records).map((page) => (
                <option key={page.name} value={page.name}>
                  {page.name}
                </option>
              ))}
            </select>
          ) : (
            <>
              <ViewMenu
                records={records}
                shown={view}
                onChoose={choose}
                onNewView={() => setCreating(true)}
              />
              {add}
            </>
          )}
        </div>
        <LayoutControls
          layout={layout}
          available={available}
          geometry={geometry}
          onLayout={(next) => {
            setLayout(next);
            if (window.innerWidth <= 680) {
              setInspecting(false);
            }
          }}
        />
        {toggle}
        <WorkspaceMenu
          docked={close !== null}
          layout={layout}
          available={available}
          view={view}
          geometry={geometry}
          onLayout={setLayout}
        />
        <ViewStatus view={view} build={build} />
        {close}
      </header>
    );
  }

  return (
    <>
      {toolbar}
      {behind && reloadEditor !== null ? (
        <EditorBehind label="Reload editor" reload={reloadEditor} floating />
      ) : null}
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
          site={site}
          onClose={() => {
            setInspecting(false);
            trigger.current?.focus();
          }}
        />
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
