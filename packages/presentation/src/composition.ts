/**
 * The page's composition root: the adapters a view page runs on, the shared
 * notebook connection, host claims, and presentation readiness.
 *
 * A view is served at `/<view>/`, below any path prefix, and its Studio API
 * at `api/marimo/v1` below that root, which the entry document names in
 * `data-marimo-studio-root`. The session layer reaches it with the browser's
 * session cookie. An exported view's entry document names its recording in
 * `data-marimo-studio-snapshot` instead, and the snapshot layer answers the
 * API from it. A view whose notebook runs in the browser names its
 * configuration in `data-marimo-studio-browser`, and the browser layer
 * answers the API from a worker that runs the notebook. Plain text, images,
 * and JSON render with the static renderer, other output with marimo's
 * renderer, which loads on first use. Controls
 * reach the runtime when the view's grant includes both widget operations,
 * and render read-only otherwise. In an exported view of several states,
 * the recorded controls switch the page between states, in one step. While
 * the notebook lists `studio.lens.read`, as it does for an authoring page
 * under `marimo-studio open`, the page mounts the notebook's Lens dock after
 * its content.
 *
 * @module
 */
import type * as SnapshotHost from "@marimo-studio/hosts/Snapshot";
import type { HttpClient } from "effect/http";

import * as Session from "@marimo-studio/hosts/Session";
import * as Notebook from "@marimo-studio/notebook/Notebook";
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import * as Widgets from "@marimo-studio/notebook/Widgets";
import * as Marimo from "@marimo-studio/outputs/Marimo";
import * as Routed from "@marimo-studio/outputs/Routed";
import * as Static from "@marimo-studio/outputs/Static";
import * as Entry from "@marimo-studio/protocol/Entry";
import { Effect, Layer, ManagedRuntime, Option, Schema, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import type { Declared } from "./values/Target.ts";

import { Claims } from "./cells/Claims.ts";
import { Connection } from "./Connection.ts";
import { Readiness } from "./Readiness.ts";
import * as RenderRecords from "./renders/Records.ts";
import * as Revisions from "./Revisions.ts";
import * as ViewStream from "./ViewStream.ts";

/** The view root, `/<view>/`, of a served view's page. */
export const viewRoot = (): URL => {
  const root = document.documentElement.getAttribute(Entry.ROOT);
  if (root === null) {
    throw new Error("The view's entry document names no view root.");
  }
  return new URL(root, location.href);
};

// The notebook record carries the operations the view's grant allows, so the
// widgets adapter is chosen once the notebook stream is ready. A notebook that
// never connects keeps controls read-only.
const widgets = Layer.unwrap(
  Effect.gen(function* () {
    const notebook = yield* Notebook.Service;
    const registry = yield* AtomRegistry.AtomRegistry;
    const settled = yield* AtomRegistry.toStream(registry, notebook.state).pipe(
      Stream.filter(
        (result) =>
          AsyncResult.isSuccess(result) || (AsyncResult.isFailure(result) && !result.waiting),
      ),
      Stream.runHead,
    );
    const record = Option.getOrUndefined(settled);
    if (record === undefined || !AsyncResult.isSuccess(record) || record.value.notebook === null) {
      return Widgets.unavailable;
    }
    // An exported view sends values to its recorded controls alone.
    const recording = recordingOf(document);
    const controls =
      recording === null
        ? undefined
        : yield* Effect.promise(() =>
            recorded(recording).then(
              (page) => (page.controls.size > 0 ? page.controls : undefined),
              // A recording that fails to load leaves the widgets without controls.
              () => undefined,
            ),
          );
    return Widgets.layer(record.value.notebook, controls);
  }),
);

const outputs = Layer.effect(
  OutputRenderer.Service,
  Effect.gen(function* () {
    return Routed.make({ static: yield* Static.make, marimo: yield* Marimo.make() });
  }),
).pipe(Layer.provide(widgets));

const decodeDeclared = Schema.decodeUnknownOption(
  Schema.fromJsonString(Schema.Record(Schema.String, Schema.String)),
);

/**
 * The variable each value the view's `view.toml` declares reads, which the
 * entry document names in `data-marimo-studio-values`.
 */
const declaredOf = (document: Document): Declared => {
  const text = document.documentElement.getAttribute(Entry.VALUES);
  if (text === null) {
    return new Map();
  }
  return new Map(Object.entries(Option.getOrElse(decodeDeclared(text), () => ({}))));
};

/** The recording an exported view's document names, or null for a served view. */
const recordingOf = (document: Document): URL | null => {
  const recording = document.documentElement.getAttribute(Entry.SNAPSHOT);
  return recording === null ? null : new URL(recording, document.baseURI);
};

/** The browser host configuration a view's document names, or null. */
const configurationOf = (document: Document): URL | null => {
  const configuration = document.documentElement.getAttribute(Entry.BROWSER);
  return configuration === null ? null : new URL(configuration, document.baseURI);
};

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

const SWAPPING_STYLE = `html[${SWAPPING_ATTRIBUTE}]::view-transition-group(*),
html[${SWAPPING_ATTRIBUTE}]::view-transition-old(*),
html[${SWAPPING_ATTRIBUTE}]::view-transition-new(*) { animation: none; }`;
let activeSwap: ViewTransition | undefined;

/**
 * Commit a switch to another recorded state with `apply`, and show it in
 * one step: the page holds its last frame in a view transition until every
 * host shows the new state and the page is ready again. A browser without
 * view transitions commits at once.
 */
const swap = (apply: () => boolean): Promise<void> => {
  const change = () => (apply() ? readiness.entered() : Promise.resolve());
  const root = document.documentElement;
  if (!("startViewTransition" in document)) {
    return change();
  }
  if (document.head.querySelector(`style[title="marimo-studio-swapping"]`) === null) {
    const style = document.createElement("style");
    style.title = "marimo-studio-swapping";
    style.textContent = SWAPPING_STYLE;
    document.head.append(style);
  }
  root.setAttribute(SWAPPING_ATTRIBUTE, "");
  const transition = document.startViewTransition(change);
  activeSwap = transition;
  const finished = () => {
    if (activeSwap !== transition) {
      return;
    }
    activeSwap = undefined;
    root.removeAttribute(SWAPPING_ATTRIBUTE);
  };
  // A transition the browser skips or times out still applied the switch.
  // A newer swap skips this one, which rejects `ready` with an AbortError.
  transition.ready.catch(() => {});
  return transition.finished.then(finished, finished);
};

let snapshotPage: Promise<SnapshotHost.Recorded> | null = null;

/** An exported view's recording, loaded once for the page. */
const recorded = (recording: URL): Promise<SnapshotHost.Recorded> =>
  (snapshotPage ??= loadSnapshot()
    .then((Snapshot) => Snapshot.open({ recording, swap }))
    .then((page) => {
      page.subscribe((shown) =>
        document.documentElement.toggleAttribute(UNRECORDED_ATTRIBUTE, shown.missing),
      );
      return page;
    }));

// Most pages run on the server host. Only an exported view loads the
// snapshot host, and only a page whose notebook runs in it the browser host.
const transport = () => {
  const recording = recordingOf(document);
  if (recording !== null) {
    return loaded(loadSnapshot, (Snapshot) => Snapshot.layer(recorded(recording)));
  }
  const configuration = configurationOf(document);
  if (configuration !== null) {
    return loaded(
      () => import("@marimo-studio/hosts/Browser"),
      (Browser) => Browser.layer({ configuration }),
    );
  }
  return Session.layer({ baseUrl: new URL("api/marimo/v1/", viewRoot()) });
};

export const readiness = new Readiness(document.documentElement);
export const connection = new Connection({
  adapters: () =>
    outputs.pipe(
      Layer.provideMerge(Notebook.layer),
      Layer.provide(transport().pipe(Layer.provideMerge(SecureRandom.layerWebCrypto))),
      Layer.provideMerge(AtomRegistry.layer),
    ),
  readiness,
  dock: document.body,
});
export const declared = declaredOf(document);
export const claims = new Claims();
export const outputClaims = new Claims();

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
    ViewStream.layer.pipe(
      Layer.provide(Session.layer({ baseUrl: viewRoot() })),
      Layer.provideMerge(Layer.succeed(AtomRegistry.AtomRegistry, AtomRegistry.make())),
    ),
  ));

let records: RenderRecords.Records | null = null;

/**
 * The records of the view's renders: its view stream, or an exported view's
 * recording. The source opens for the first render host. Null when the page
 * runs its notebook in the browser.
 */
export const renders: RenderRecords.Records | null =
  configurationOf(document) !== null
    ? null
    : {
        subscribe: (listener) => {
          if (records === null) {
            const recording = recordingOf(document);
            records =
              recording === null
                ? RenderRecords.live(viewRoot(), viewStream())
                : RenderRecords.recorded(recorded(recording), new URL(document.baseURI));
          }
          return records.subscribe(listener);
        },
      };

/**
 * Tell the window that frames a served view's page which view the page shows,
 * with an `Entry.ViewShown` message. A link inside the frame can open another
 * view's page, and only the page knows where the frame went.
 */
export function announceView(window: Window): void {
  if (
    window.parent === window ||
    window.document.documentElement.getAttribute(Entry.ROOT) === null
  ) {
    return;
  }
  const view = decodeURIComponent(viewRoot().pathname.split("/").filter(Boolean).at(-1) ?? "");
  const message: Entry.ViewShown = { type: Entry.VIEW_SHOWN, view };
  // The message names only the view, which the URL the frame loaded already
  // told the window that frames it, so the page posts to any origin.
  window.parent.postMessage(message, "*");
}

/**
 * Reload the page when its view publishes a revision other than the one its
 * entry document names in `data-marimo-studio-revision`, keeping the scroll
 * position. Only a page that is the window's top document follows its
 * revision: a page in a frame belongs to the page that frames it. A view's
 * policy lets only the Studio shell and the view's own origin frame it, and
 * the shell loads each new revision into its preview frames itself. An
 * exported view, and a view whose notebook runs in the page, keep the
 * revision they loaded.
 */
export function followRevisions(window: Window): void {
  const loaded = window.document.documentElement.dataset.marimoStudioRevision;
  if (
    loaded === undefined ||
    window.top !== window ||
    recordingOf(window.document) !== null ||
    configurationOf(window.document) !== null
  ) {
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
    void readiness.ready().then(() => window.scrollTo(...scroll));
  }
}
