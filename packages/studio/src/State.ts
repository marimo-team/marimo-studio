/**
 * Reduce the workspace stream into the records the shell shows, and select a
 * view's documents and build from them.
 *
 * `reduce` folds the events of `/api/events` into `State`. A record event
 * replaces the record with the same identity: the workspace, a view's name,
 * or a document's or build's id. `<kind>.removed` deletes the record, and
 * removing a view also deletes its documents and its build. `reset` starts
 * over. Both functions are pure.
 *
 * @module
 */
import type * as Diagnostics from "@marimo-studio/protocol/Diagnostic";
import type * as Views from "@marimo-studio/protocol/View";
import type * as Api from "@marimo-studio/protocol/Workspace";

export type Workspace = typeof Api.Workspace.Type;
export type View = typeof Views.View.Type;
export type Document = typeof Api.Document.Type;
export type DocumentContent = typeof Api.DocumentContent.Type;
export type Build = typeof Api.Build.Type;
export type Diagnostic = Diagnostics.Diagnostic;
export type SourceLocation = NonNullable<Diagnostic["source"]>;
export type ViewName = typeof Views.ViewName.Type;
export type DocumentPath = typeof Api.DocumentPath.Type;
export type Starter = typeof Api.Starter.Type;
export type Setting = Starter["settings"][number];
export type SettingValue = Setting["default"];

/** The notebook's views as the workspace stream describes them. */
export interface State {
  /** The notebook's Studio configuration, or null before the snapshot names it. */
  readonly workspace: Workspace | null;
  /** Every view, by name. */
  readonly views: ReadonlyMap<string, View>;
  /** Every view's documents, by id, in the order the stream listed them. */
  readonly documents: ReadonlyMap<string, Document>;
  /** The latest build of each view that has one, by id. */
  readonly builds: ReadonlyMap<string, Build>;
}

export const initial = (): State => ({
  workspace: null,
  views: new Map(),
  documents: new Map(),
  builds: new Map(),
});

const replaced = <A>(records: ReadonlyMap<string, A>, id: string, record: A) =>
  new Map(records).set(id, record);

const without = <A>(records: ReadonlyMap<string, A>, keep: (id: string, record: A) => boolean) =>
  new Map([...records].filter(([id, record]) => keep(id, record)));

/** Apply one event of the workspace stream. */
export function reduce(state: State, event: Api.ClientStreamEvent): State {
  if ("_tag" in event) {
    return state;
  }
  switch (event.event) {
    case "workspace":
      return { ...state, workspace: event.data.workspace };
    case "view":
      return { ...state, views: replaced(state.views, event.data.view.name, event.data.view) };
    case "document":
      return {
        ...state,
        documents: replaced(state.documents, event.data.document.id, event.data.document),
      };
    case "build":
      return { ...state, builds: replaced(state.builds, event.data.build.id, event.data.build) };
    case "view.removed": {
      const name = event.data.id;
      return {
        ...state,
        views: without(state.views, (id) => id !== name),
        documents: without(state.documents, (_, document) => document.view !== name),
        builds: without(state.builds, (_, build) => build.view !== name),
      };
    }
    case "document.removed":
      return { ...state, documents: without(state.documents, (id) => id !== event.data.id) };
    case "build.removed":
      return { ...state, builds: without(state.builds, (id) => id !== event.data.id) };
    case "reset":
      return initial();
    case "ready":
      return state;
  }
}

/** Every view, by name. */
export const views = (state: State): ReadonlyArray<View> =>
  [...state.views.values()].toSorted((a, b) => a.name.localeCompare(b.name));

/**
 * The view the shell shows: the first of `preferred` that exists, else the
 * default view, else the first view by name. Null for a notebook without
 * views.
 */
export function shown(state: State, ...preferred: ReadonlyArray<string | null>): View | null {
  const named = (name: string | null | undefined) =>
    name === null || name === undefined ? undefined : state.views.get(name);
  for (const name of preferred) {
    const view = named(name);
    if (view !== undefined) {
      return view;
    }
  }
  return named(state.workspace?.default_view) ?? views(state)[0] ?? null;
}

/** The documents of view `name`, in the order the stream listed them. */
export const documents = (state: State, name: string): ReadonlyArray<Document> =>
  [...state.documents.values()].filter((document) => document.view === name);

/**
 * The documents view `name` lists in its Source pane: its documents in the
 * workspace, then each document in `held` whose record left the workspace.
 * `held` maps each document with work the author has not let go of to the
 * last record the workspace listed for it.
 */
export function sourceDocuments(
  state: State,
  name: string,
  held: ReadonlyMap<string, Document>,
): ReadonlyArray<Document> {
  const listed = documents(state, name);
  const paths = new Set(listed.map(({ path }) => path));
  return [
    ...listed,
    ...[...held.values()].filter(({ view, path }) => view === name && !paths.has(path)),
  ];
}

/** The document a view's Source pane opens first: its first editable page source. */
export const firstDocument = (documents: ReadonlyArray<Document>): Document | undefined =>
  documents.find((document) => document.path !== "view.toml" && document.access === "edit") ??
  documents[0];

/**
 * `held` after the model of the document at `path` in view `name` changes:
 * the document's latest record while the model is `pending`, and none once it
 * settles. A record that left the workspace stays as it was last listed.
 */
export function hold(
  held: ReadonlyMap<string, Document>,
  state: State,
  name: string,
  path: string,
  pending: boolean,
): ReadonlyMap<string, Document> {
  const kept = [...held.values()].find((document) => document.path === path);
  const listed = documents(state, name).find((document) => document.path === path);
  const latest = pending ? (listed ?? kept) : undefined;
  if (latest === kept) {
    return held;
  }
  const next = new Map([...held].filter(([, document]) => document.path !== path));
  if (latest !== undefined) {
    next.set(latest.id, latest);
  }
  return next;
}

/** The latest build of view `name`. */
export const build = (state: State, name: string): Build | undefined =>
  [...state.builds.values()].find((build) => build.view === name);

/** Where a view's latest build is, as the shell reports it. */
export type BuildStatus =
  | { readonly kind: "unbuilt" }
  | { readonly kind: "running"; readonly activity: typeof Api.BuildActivity.Type }
  | { readonly kind: "succeeded"; readonly diagnostics: ReadonlyArray<Diagnostic> }
  | { readonly kind: "failed"; readonly diagnostics: ReadonlyArray<Diagnostic> }
  /** The view's project folder was removed from disk. */
  | { readonly kind: "removed"; readonly diagnostics: ReadonlyArray<Diagnostic> };

/** The build diagnostic of a view whose project folder was removed. */
export const VIEW_PROJECT_MISSING = "view-project-missing";

export function buildStatus(build: Build | undefined): BuildStatus {
  if (build === undefined) {
    return { kind: "unbuilt" };
  }
  const state = build.state;
  if (state.status === "running") {
    return { kind: "running", activity: state.activity };
  }
  if (state.diagnostics.some(({ code }) => code === VIEW_PROJECT_MISSING)) {
    return { kind: "removed", diagnostics: state.diagnostics };
  }
  return { kind: state.outcome.kind, diagnostics: state.diagnostics };
}

/**
 * The problems a build reported, errors first, for `path` when given. A
 * succeeded build can still report warnings.
 */
export function diagnostics(status: BuildStatus, path?: string): ReadonlyArray<Diagnostic> {
  if (status.kind === "unbuilt" || status.kind === "running") {
    return [];
  }
  const matching =
    path === undefined
      ? status.diagnostics
      : status.diagnostics.filter((diagnostic) => diagnostic.source?.path === path);
  return matching.toSorted(
    (a, b) => Number(b.severity === "error") - Number(a.severity === "error"),
  );
}
