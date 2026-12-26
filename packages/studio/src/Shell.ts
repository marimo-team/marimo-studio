/**
 * The shell's state as atoms over one workspace layer.
 *
 * The shell retains pending drafts across tab changes, and keeps their tabs
 * after their files leave the workspace. Clean documents expire five minutes
 * after the last pane closes. Selecting another view
 * releases its predecessor's preview and launches the new one. The layout
 * persists in browser storage.
 *
 * @module
 */
import type * as Entry from "@marimo-studio/protocol/Entry";
import type * as Api from "@marimo-studio/protocol/Workspace";
import type { Layer } from "effect";
import type { AtomRegistry } from "effect/reactivity";

import { Effect, Option, Schedule, Stream } from "effect";
import { AsyncResult, Atom } from "effect/reactivity";

import * as Document from "./Document.ts";
import * as Layout from "./Layout.ts";
import * as Preview from "./Preview.ts";
import * as State from "./State.ts";
import * as Workspace from "./Workspace.ts";

const LAYOUT_KEY = "marimo-studio:layout";

const storage = (): Storage | null => {
  try {
    return globalThis.localStorage;
  } catch {
    return null;
  }
};

export const make = (layer: Layer.Layer<Workspace.Service, never, AtomRegistry.AtomRegistry>) => {
  const runtime = Atom.runtime(layer);
  const workspace = runtime.atom(Workspace.Service).pipe(Atom.keepAlive);

  /** The workspace's records, failed or waiting while its stream is. */
  const state = Atom.readable((get) =>
    AsyncResult.flatMap(get(workspace), (service) => get(service.state)),
  ).pipe(Atom.keepAlive);

  /** The view the author chose, kept in the address bar as `?view=`. */
  const chosen = Atom.searchParam("view").pipe(Atom.keepAlive);

  /**
   * The view the shell shows while `?view=` names none of the workspace's
   * views: the view it opened while that view exists, else the default view.
   * Each step that changes the records rebuilds it from the view it held, so
   * a change of the default view moves nobody who is looking at a view.
   */
  const opened = Atom.readable((get): string | null => {
    const previous = Option.getOrNull(get.self<string | null>());
    const result = get(state);
    return AsyncResult.isSuccess(result)
      ? (State.shown(result.value, previous)?.name ?? null)
      : previous;
  }).pipe(Atom.keepAlive);

  /** The view the shell shows: the chosen one while it exists, else `opened`. */
  const shown = Atom.readable((get) =>
    AsyncResult.map(get(state), (records) =>
      State.shown(records, get(chosen) || null, get(opened)),
    ),
  );

  /**
   * The layout the author arranged, or undefined before they arrange one.
   * The shell shows it through `Layout.restore` with the surfaces of the
   * notebook's workspace.
   */
  const layout = Atom.writable(
    (): Layout.Layout | undefined => {
      const store = storage();
      return store === null ? undefined : Layout.load(store, LAYOUT_KEY);
    },
    (context, next: Layout.Layout) => {
      context.setSelf(next);
      const store = storage();
      try {
        if (store !== null) {
          Layout.save(store, LAYOUT_KEY, next);
        }
      } catch {
        // A browser that refuses storage keeps the layout for this page only.
      }
    },
  ).pipe(Atom.keepAlive);

  /**
   * The last record the workspace listed for each document of a view with
   * work the author has not let go of, by document id. The Code pane keeps
   * a tab for each one after its record leaves.
   */
  const held = Atom.family((_view: string) =>
    Atom.make<ReadonlyMap<string, State.Document>>(new Map()).pipe(Atom.keepAlive),
  );

  /**
   * Which document a view's Code pane shows, by path: the one the author
   * picked, else the first document the pane listed. The pane keeps showing
   * it, so a file another writer adds or renames moves nobody.
   */
  const tab = Atom.family((view: string) =>
    Atom.writable(
      (get): string | null => {
        const previous = Option.getOrNull(get.self<string | null>());
        const result = get(state);
        if (previous !== null || !AsyncResult.isSuccess(result)) {
          return previous;
        }
        return (
          State.firstDocument(State.sourceDocuments(result.value, view, get(held(view))))?.path ??
          null
        );
      },
      (context, path: string) => context.setSelf(path),
    ).pipe(Atom.setIdleTTL("5 minutes")),
  );

  // Each document's model, apart from `document`, which reads it, so the
  // model keeps its own idle time. A pending model mounts its own atom, which
  // holds it past the idle time until it settles.
  const documents = Atom.family((address: Workspace.Address) => {
    /** Keep the document's latest record in `held` while its model is pending. */
    const hold = (registry: AtomRegistry.AtomRegistry, pending: boolean) => {
      const records = registry.get(held(address.view));
      const current = registry.get(state);
      const next = State.hold(
        records,
        AsyncResult.isSuccess(current) ? current.value : State.initial(),
        address.view,
        address.path,
        pending,
      );
      if (next !== records) {
        registry.set(held(address.view), next);
      }
    };
    const model: Atom.Atom<AsyncResult.AsyncResult<Document.Interface>> = runtime
      .atom((get) =>
        Effect.tap(Document.make(address), (handle) =>
          Effect.sync(() => {
            let release: (() => void) | null = null;
            get.addFinalizer(() => release?.());
            get.subscribe(
              handle.model,
              (value) => {
                const pending = Document.pending(value);
                if (pending) {
                  release ??= get.registry.mount(model);
                } else if (release !== null) {
                  release();
                  release = null;
                }
                hold(get.registry, pending);
              },
              { immediate: true },
            );
          }),
        ),
      )
      .pipe(Atom.setIdleTTL("5 minutes"));
    return model;
  });

  const command = <Input, Output>(
    select: (
      workspace: Workspace.Interface,
    ) => (input: Input) => Effect.Effect<Output, Workspace.CommandError>,
  ) => runtime.fn((input: Input) => Workspace.Service.use((workspace) => select(workspace)(input)));

  const ticks = Atom.make(Stream.fromSchedule(Schedule.spaced("2 seconds")));
  /** The notebooks, read again on focus, and every 2 seconds times what `every` gives for them. */
  const inspected = (every: (list: typeof Api.SourceList.Type) => number) =>
    runtime.atom(Workspace.Service.use((service) => service.sources)).pipe(
      Atom.transform((get, source) => {
        const refresh = () => {
          if (!document.hidden && !get.once(source).waiting) {
            get.refresh(source);
          }
        };
        get.subscribe(ticks, (tick) => {
          const list = AsyncResult.getOrElse(get.once(source), () => null);
          const count = AsyncResult.getOrElse(tick, () => 0);
          if (list === null || count % every(list) === 0) {
            refresh();
          }
        });
        get.subscribe(Atom.windowFocusSignal, refresh);
        return get(source);
      }),
      Atom.setIdleTTL(0),
    );

  return {
    state,
    shown,
    chosen,
    layout,
    /** What **Results** lists while it is open. */
    sources: inspected(() => 2),
    /** What Preview follows: closely until each notebook has live results, then for one that stops. */
    waiting: inspected(({ sources }) =>
      sources.every(({ results }) => results === "live") ? 5 : 1,
    ),
    addSource: command((workspace) => workspace.addSource),
    openSource: command((workspace) => workspace.openSource),
    starters: runtime
      .atom(Workspace.Service.use((service) => service.starters))
      .pipe(Atom.setIdleTTL("30 seconds")),
    createView: command((workspace) => workspace.createView),
    updateView: command((workspace) => workspace.updateView),
    deleteView: command((workspace) => workspace.deleteView),
    launchView: command((workspace) => workspace.launchView),
    held,
    tab,
    /**
     * The place a view's Code pane moves its editor to once it shows that
     * document, or null when there is none to visit.
     */
    reveal: Atom.family((_view: string) =>
      Atom.make<Reveal | null>(null).pipe(Atom.setIdleTTL("5 minutes")),
    ),
    /** The problems the page on screen in a view's Preview reports. */
    page: Atom.family((_view: string) =>
      Atom.make<ReadonlyArray<Entry.PageDiagnostic>>([]).pipe(Atom.setIdleTTL("5 minutes")),
    ),
    /** The document at an address, its model read in the same step. */
    document: Atom.family((address: Workspace.Address) =>
      Atom.readable((get) =>
        AsyncResult.map(get(documents(address)), (handle) => ({
          handle,
          model: get(handle.model),
        })),
      ),
    ),
    preview: Atom.family((view: State.ViewName) =>
      runtime.atom(Preview.make(view)).pipe(Atom.setIdleTTL(0)),
    ),
  };
};

/** A place in a view's source the author chose, such as a diagnostic's location. */
export interface Reveal extends State.SourceLocation {
  /** Tells two visits to the same place apart. */
  readonly visit: number;
}

/** The atoms and commands of one shell. */
export type Shell = ReturnType<typeof make>;
