/**
 * The page's composition root. A notebook source owns its connection,
 * recording, renderer, and output claims. The page combines their readiness
 * and follows its own view revision stream.
 *
 * @module
 */
import type * as SnapshotHost from "@marimo-studio/hosts/Snapshot";
import type { HttpClient } from "effect/http";

import * as Session from "@marimo-studio/hosts/Session";
import * as Notebook from "@marimo-studio/notebook/Notebook";
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import * as Widgets from "@marimo-studio/notebook/Widgets";
import * as Routed from "@marimo-studio/outputs/Routed";
import * as Static from "@marimo-studio/outputs/Static";
import * as Entry from "@marimo-studio/protocol/Entry";
import * as Reference from "@marimo-studio/protocol/Reference";
import { Effect, Layer, ManagedRuntime, Option, Schema } from "effect";
import { SecureRandom } from "effect/crypto";
import { AtomRegistry } from "effect/reactivity";

import type { Source } from "./Sources.ts";

import { Connection } from "./Connection.ts";
import { notice } from "./Notice.ts";
import { Claims } from "./outputs/Claims.ts";
import { Readiness } from "./Readiness.ts";
import * as RenderRecords from "./renders/Records.ts";
import * as Revisions from "./Revisions.ts";
import { ownSource, resolver } from "./Sources.ts";
import * as ViewStream from "./ViewStream.ts";

/** The page's root: `/<view>/` of a served view, or an exported page's folder. */
export const viewRoot = (): URL => {
  const root = document.documentElement.getAttribute(Entry.ROOT);
  return root === null ? new URL("./", document.baseURI) : new URL(root, location.href);
};

/**
 * Tell the window that frames the page, with an `Entry.ControlsSent` message,
 * that a control value the page sent reached the notebook whose editor that
 * window shows.
 */
const announceControls = () => {
  if (window.parent === window) {
    return;
  }
  const message: Entry.ControlsSent = { type: Entry.CONTROLS_SENT };
  window.parent.postMessage(message, "*");
};

const announcing = Layer.effect(
  Widgets.Service,
  Effect.gen(function* () {
    const widgets = yield* Widgets.Service;
    return Widgets.Service.of({
      ...widgets,
      send: (request, key, writes) =>
        widgets
          .send(request, key, writes)
          .pipe(
            Effect.tap(() =>
              request.kind === "set_values" ? Effect.sync(announceControls) : Effect.void,
            ),
          ),
      set: (controls) =>
        widgets.set(controls).pipe(Effect.tap(() => Effect.sync(announceControls))),
    });
  }),
);

/** Whether the view's own notebook runs in marimo, where an editor can show it. */
const inEditor = ({ name, snapshot, browser }: SourceEntry) =>
  name === null &&
  snapshot === undefined &&
  browser === undefined &&
  document.documentElement.hasAttribute(Entry.ROOT);

const widgets = (entry: SourceEntry, recorded: Recording | null) => {
  if (recorded !== null) {
    return Layer.unwrap(
      Effect.promise(() =>
        recorded().then(
          (page) => Widgets.layer(page.controls),
          () => Widgets.unavailable,
        ),
      ),
    );
  }
  return inEditor(entry) ? announcing.pipe(Layer.provide(Widgets.layer())) : Widgets.layer();
};

const outputs = (entry: SourceEntry, recorded: Recording | null, assetBase: URL | undefined) =>
  Layer.effect(
    OutputRenderer.Service,
    Effect.gen(function* () {
      const Marimo = yield* Effect.promise(() => import("@marimo-studio/outputs/Marimo"));
      return Routed.make({
        static: yield* Static.make,
        marimo: yield* assetBase === undefined
          ? Marimo.make()
          : Marimo.make({ isolated: true, assetBase }),
      });
    }),
  ).pipe(Layer.provideMerge(widgets(entry, recorded)));

const ValueNames = Schema.Record(Schema.String, Schema.String);
const decodeSources = Schema.decodeUnknownOption(
  Schema.fromJsonString(
    Schema.Record(
      Schema.String,
      Schema.Struct({
        snapshot: Schema.optionalKey(Schema.String),
        browser: Schema.optionalKey(Schema.String),
        values: Schema.optionalKey(ValueNames),
        cells: Schema.optionalKey(Schema.Array(Schema.String)),
        code: Schema.optionalKey(Schema.Boolean),
      }),
    ),
  ),
);

/** How the page reaches each notebook it reads, by source, as its document says. */
const entries = Object.entries(
  Option.getOrElse(
    decodeSources(document.documentElement.getAttribute(Entry.SOURCES) ?? Entry.DEFAULT_SOURCES),
    () => ({}),
  ),
).map(([name, entry]) => ({ ...entry, name: name === "" ? null : name }));
type SourceEntry = (typeof entries)[number];

/** A layer whose module `load` imports when the layer builds. */
const loaded = <M>(
  load: () => Promise<M>,
  layer: (module: M) => Layer.Layer<HttpClient.HttpClient, never, SecureRandom.SecureRandom>,
): Layer.Layer<HttpClient.HttpClient, never, SecureRandom.SecureRandom> =>
  Layer.unwrap(Effect.map(Effect.promise(load), layer));

const loadSnapshot = () => import("@marimo-studio/hosts/Snapshot");

/** Present on `<html>` while a view transition shows a switch between recorded states. */
const SWAPPING_ATTRIBUTE = "data-marimo-studio-swapping";

/**
 * Present on `<html>` while an exported view's controls hold values that
 * select no recorded state, so the page keeps the state it shows.
 */
const UNRECORDED_ATTRIBUTE = "data-marimo-studio-unrecorded";

let activeSwap: ViewTransition | undefined;

/**
 * Commit a switch to another recorded state with `apply`, and show it in
 * one step: the page holds its last frame in a view transition until every
 * host shows the new state and the page is ready again. A browser without
 * view transitions commits at once.
 */
const swap = (source: string | null, apply: () => boolean): Promise<void> => {
  const change = () => (apply() ? readiness.entered(source) : Promise.resolve());
  const root = document.documentElement;
  if (!("startViewTransition" in document)) {
    return change();
  }
  root.setAttribute(SWAPPING_ATTRIBUTE, "");
  const transition = document.startViewTransition(async () => {
    await change();
    // The transition overlay intercepts taps even after the results are ready.
    // Release it before the browser starts its crossfade.
    transition.skipTransition();
  });
  activeSwap = transition;
  const finished = () => {
    if (activeSwap !== transition) {
      return;
    }
    activeSwap = undefined;
    root.removeAttribute(SWAPPING_ATTRIBUTE);
  };
  // Skipping the animation rejects `ready` even when the update succeeded.
  transition.ready.catch(() => {});
  return transition.finished.then(finished, finished);
};

type Recording = () => Promise<SnapshotHost.Recorded>;

const missingStates = new Set<string | null>();

/** A recording owns its playback state even when its connection closes. */
const recordingFor = (source: string | null, recording: URL): Recording => {
  let opened: Promise<SnapshotHost.Recorded> | undefined;
  return () =>
    (opened ??= loadSnapshot()
      .then((Snapshot) => Snapshot.open({ recording, swap: (apply) => swap(source, apply) }))
      .then((page) => {
        page.subscribe(({ missing }) => {
          if (missing) {
            missingStates.add(source);
          } else {
            missingStates.delete(source);
          }
          document.documentElement.toggleAttribute(UNRECORDED_ATTRIBUTE, missingStates.size > 0);
        });
        return page;
      }));
};

/** Requests to Studio below `baseUrl`, with the headers its server requires. */
const session = (baseUrl: URL) =>
  Session.layer({ baseUrl, headers: Entry.headersOf(document.documentElement) });

/** The root of a notebook's Studio API and files. */
const sourceRoot = (name: string | null): URL =>
  name === null ? viewRoot() : new URL(`sources/${name}/`, viewRoot());

// Most pages run on the server host. Only an exported view loads the
// snapshot host, and only a page whose notebook runs in it the browser host.
const transport = ({ name, browser, cells }: SourceEntry, recorded: Recording | null) => {
  if (recorded !== null) {
    return loaded(loadSnapshot, (Snapshot) => Snapshot.layer(recorded()));
  }
  if (browser !== undefined) {
    const configuration = new URL(browser, document.baseURI);
    return loaded(
      () => import("@marimo-studio/hosts/Browser"),
      (Browser) =>
        Browser.layer({ configuration, cells: cells === undefined ? null : new Set(cells) }),
    );
  }
  return session(new URL("api/marimo/v1/", sourceRoot(name)));
};

export const readiness = new Readiness(document.documentElement, notice(window));
const makeSource = (entry: SourceEntry, recorded: Recording | null): Source => {
  const { name, snapshot, values, cells, code = false } = entry;
  // The renderer of a named notebook keeps its files and styles to itself.
  const files = snapshot === undefined ? sourceRoot(name) : new URL(snapshot, document.baseURI);
  const assetBase = name === null ? undefined : files;
  return {
    name,
    declared: new Map(Object.entries(values ?? {})),
    outputClaims: new Claims(),
    connection: new Connection({
      adapters: () =>
        outputs(entry, recorded, assetBase).pipe(
          Layer.provideMerge(Notebook.layer),
          Layer.provide(
            transport(entry, recorded).pipe(Layer.provideMerge(SecureRandom.layerWebCrypto)),
          ),
          Layer.provideMerge(AtomRegistry.layer),
        ),
      readiness,
      grant: { cells: cells === undefined ? null : new Set(cells), code },
      source: name,
      hosted: recorded === null && entry.browser === undefined,
      dock: name === null ? document.body : null,
    }),
  };
};

/** The recording of each notebook that has one. */
const recordings = new Map(
  entries.flatMap(({ name, snapshot }) =>
    snapshot === undefined
      ? []
      : [[name, recordingFor(name, new URL(snapshot, document.baseURI))] as const],
  ),
);

/** The notebooks of the page, by source. */
export const sources = new Map(
  entries.map((entry) => [entry.name, makeSource(entry, recordings.get(entry.name) ?? null)]),
);

export const resolve = resolver(sources);

/** Whether a notebook of the page runs behind the gateway. */
const served = entries.some(
  ({ snapshot, browser }) => snapshot === undefined && browser === undefined,
);

/** The recorded state the page shows of each notebook that has a recording. */
const shownStates: ViewStream.States = {
  current: Effect.forEach(
    recordings,
    ([source, open]) =>
      Effect.promise(() =>
        open().then(
          (page) => [Reference.format({ source, target: page.shown().id })],
          () => [],
        ),
      ),
    { concurrency: "unbounded" },
  ).pipe(Effect.map((states) => states.flat())),
  changed: Effect.callback<void>((resume) => {
    const stops: Array<() => void> = [];
    let waiting = true;
    for (const open of recordings.values()) {
      void open().then(
        (page) => {
          const { id } = page.shown();
          if (waiting) {
            stops.push(page.subscribe((shown) => shown.id !== id && resume(Effect.void)));
          }
        },
        () => {},
      );
    }
    return Effect.sync(() => {
      waiting = false;
      for (const stop of stops) {
        stop();
      }
    });
  }),
};

let stream: ManagedRuntime.ManagedRuntime<
  ViewStream.Service | AtomRegistry.AtomRegistry,
  never
> | null = null;

/**
 * The page's view stream, which the revision follower and the render hosts
 * share. It is made for the first of them, since only a served view has one,
 * and its connection opens then.
 */
const viewStream = () =>
  (stream ??= ManagedRuntime.make(
    ViewStream.layer(recordings.size === 0 ? undefined : shownStates).pipe(
      Layer.provide(session(viewRoot())),
      Layer.provideMerge(Layer.succeed(AtomRegistry.AtomRegistry, AtomRegistry.make())),
    ),
  ));

let records: RenderRecords.Records | null = null;

/**
 * The records of the view's renders, which open for the first render host:
 * those made with the page's recordings, and those of its view stream while a
 * notebook runs behind the gateway. Null when every notebook runs in the page.
 */
export const renders: RenderRecords.Records | null =
  entries.length > 0 && entries.every(({ browser }) => browser !== undefined)
    ? null
    : {
        subscribe: (listener) => {
          records ??= RenderRecords.merged(
            [
              ...(served ? [RenderRecords.live(viewRoot(), viewStream())] : []),
              ...(recordings.size > 0
                ? [
                    RenderRecords.recorded(
                      viewRoot(),
                      new Map(Array.from(recordings, ([name, open]) => [name, open()] as const)),
                    ),
                  ]
                : []),
            ],
            viewRoot(),
          );
          return records.subscribe(listener);
        },
      };

/**
 * Tell the window that frames a served view's page which view the page shows,
 * with an `Entry.ViewShown` message. A link inside the frame can open another
 * view's page, and only the page knows where the frame went.
 */
export function announceView(window: Window): void {
  const root = window.document.documentElement;
  const revision = root.dataset.marimoStudioRevision;
  if (window.parent === window || revision === undefined || !root.hasAttribute(Entry.ROOT)) {
    return;
  }
  const view = decodeURIComponent(viewRoot().pathname.split("/").filter(Boolean).at(-1) ?? "");
  const message: Entry.ViewShown = { type: Entry.VIEW_SHOWN, view, revision };
  root.setAttribute("data-marimo-studio-preview", "");
  Revisions.previewScroll(window);
  reportDiagnostics(window, revision);
  // The gateway places the runtime before the page's own module scripts.
  window.document.addEventListener(
    "DOMContentLoaded",
    () => window.parent.postMessage(message, "*"),
    { once: true },
  );
}

/**
 * Post the page's diagnostics to the Studio shell once the shell says the
 * page's frame is on screen, and again each time they change. The page
 * answers only the origin of the shell's own message.
 */
function reportDiagnostics(window: Window, revision: string): void {
  let stop: (() => void) | null = null;
  window.addEventListener("message", (event) => {
    if (event.source !== window.parent || !Revisions.isFrameShown(event.data) || stop !== null) {
      return;
    }
    const shell = event.origin;
    stop = readiness.follow((diagnostics) => {
      const message: Entry.PageDiagnostics = {
        type: Entry.PAGE_DIAGNOSTICS,
        revision,
        diagnostics,
      };
      window.parent.postMessage(message, shell);
    });
  });
}

/**
 * Reload the page when its view publishes a revision other than the one its
 * entry document names in `data-marimo-studio-revision`, keeping the scroll
 * position. Only a page that is the window's top document follows its
 * revision: a page in a frame belongs to the page that frames it. A view's
 * policy lets only the Studio shell and the view's own origin frame it, and
 * the shell loads each new revision into its preview frames itself. A page
 * whose notebooks are all recorded or run in the page keeps the revision it
 * loaded. The page scrolls back once its own notebook's results show, or the
 * first of several.
 */
export function followRevisions(window: Window): void {
  const loaded = window.document.documentElement.dataset.marimoStudioRevision;
  if (loaded === undefined || window.top !== window || !served) {
    return;
  }
  viewStream().runFork(
    Effect.scoped(
      Effect.andThen(
        Revisions.follow({ loaded, reload: () => Revisions.reloadKeepingScroll(window) }),
        Effect.never,
      ),
    ),
  );
  const scroll = Revisions.takeScroll(window);
  if (scroll !== null) {
    const own = ownSource(sources);
    const settled = own === undefined ? [...sources.keys()] : [own.name];
    void Promise.race(settled.map((source) => readiness.entered(source))).then(() =>
      window.scrollTo(...scroll),
    );
  }
}
