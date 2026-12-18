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
import { Effect, Layer, ManagedRuntime, Option, Schema } from "effect";
import { SecureRandom } from "effect/crypto";
import { AtomRegistry } from "effect/reactivity";

import type { SelectSource, SourceRuntime, SourceSelection } from "./Sources.ts";
import type { Declared } from "./values/Target.ts";

import { Connection } from "./Connection.ts";
import { notice } from "./Notice.ts";
import { Claims } from "./outputs/Claims.ts";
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

/**
 * Tell the window that frames a served view's page, with an
 * `Entry.ControlsSent` message, that a control value the page sent reached
 * the runtime.
 */
const announceControls = () => {
  if (window.parent === window || !document.documentElement.hasAttribute(Entry.ROOT)) {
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
    });
  }),
);

const widgets = (recorded: Recording | null) =>
  recorded === null
    ? announcing.pipe(Layer.provide(Widgets.layer()))
    : Layer.unwrap(
        Effect.promise(() =>
          recorded().then(
            (page) => Widgets.layer(page.controls),
            () => Widgets.unavailable,
          ),
        ),
      );

const outputs = (recorded: Recording | null, assetBase: URL | undefined) =>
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
  ).pipe(Layer.provide(widgets(recorded)));

const ValueNames = Schema.Record(Schema.String, Schema.String);
const decodeDeclared = Schema.decodeUnknownOption(Schema.fromJsonString(ValueNames));
const decodeSources = Schema.decodeUnknownOption(
  Schema.fromJsonString(Schema.Record(Schema.String, Schema.Unknown)),
);
const decodeSource = Schema.decodeUnknownOption(
  Schema.Struct({
    snapshot: Schema.optionalKey(Schema.String),
    values: Schema.optionalKey(ValueNames),
  }),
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

/**
 * A status line at the end of `<body>` that tells readers the results show
 * the last recorded state. It stays in the document, empty while every
 * control holds a recorded value, so assistive technology announces it.
 */
const UNRECORDED_NOTICE = "data-marimo-studio-unrecorded-notice";
const UNRECORDED_TEXT =
  "This combination of settings was not recorded. The results show the last recorded one.";

let unrecordedNotice: HTMLElement | null = null;

const showUnrecorded = (unrecorded: boolean) => {
  document.documentElement.toggleAttribute(UNRECORDED_ATTRIBUTE, unrecorded);
  if (unrecordedNotice === null) {
    unrecordedNotice = document.createElement("p");
    unrecordedNotice.setAttribute(UNRECORDED_NOTICE, "");
    unrecordedNotice.setAttribute("role", "status");
    document.body.append(unrecordedNotice);
  }
  unrecordedNotice.textContent = unrecorded ? UNRECORDED_TEXT : "";
};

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
          showUnrecorded(missingStates.size > 0);
        });
        return page;
      }));
};

// Most pages run on the server host. Only an exported view loads the
// snapshot host, and only a page whose notebook runs in it the browser host.
const transport = (source: string | null, recorded: Recording | null) => {
  if (recorded !== null) {
    return loaded(loadSnapshot, (Snapshot) => Snapshot.layer(recorded()));
  }
  const configuration = source === null ? configurationOf(document) : null;
  if (configuration !== null) {
    return loaded(
      () => import("@marimo-studio/hosts/Browser"),
      (Browser) => Browser.layer({ configuration }),
    );
  }
  const base = source === null ? viewRoot() : sourceRoot(source);
  return Session.layer({
    baseUrl: new URL("api/marimo/v1/", base),
    headers: Entry.headersOf(document.documentElement),
  });
};

const sourceRoot = (source: string): URL => new URL(`sources/${source}/`, viewRoot());

export const readiness = new Readiness(document.documentElement, notice(document));
const makeSource = (
  name: string | null,
  declared: Declared,
  recorded: Recording | null,
  assetBase?: URL,
): SourceRuntime => ({
  name,
  declared,
  outputClaims: new Claims(),
  connection: new Connection({
    adapters: () =>
      outputs(recorded, assetBase).pipe(
        Layer.provideMerge(Notebook.layer),
        Layer.provide(
          transport(name, recorded).pipe(Layer.provideMerge(SecureRandom.layerWebCrypto)),
        ),
        Layer.provideMerge(AtomRegistry.layer),
      ),
    readiness,
    source: name,
    hosted: recorded === null && (name !== null || configurationOf(document) === null),
    dock: name === null ? document.body : null,
  }),
});

const implicitSnapshot = recordingOf(document);
const implicitRecording = implicitSnapshot === null ? null : recordingFor(null, implicitSnapshot);
const sourceAttribute = document.documentElement.getAttribute(Entry.SOURCES);

const sources = new Map<string | null, SourceSelection>();
if (sourceAttribute === null) {
  sources.set(null, { source: makeSource(null, declaredOf(document), implicitRecording) });
} else {
  const metadata = Option.getOrElse(decodeSources(sourceAttribute), () => ({}));
  for (const [name, entry] of Object.entries(metadata)) {
    const decoded = decodeSource(entry);
    if (Option.isNone(decoded) || !/^[a-z][a-z0-9-]*$/.test(name)) {
      sources.set(name, invalidSource(name));
      continue;
    }
    const { values, snapshot } = decoded.value;
    try {
      const assetBase =
        snapshot === undefined ? sourceRoot(name) : new URL(snapshot, document.baseURI);
      const recorded = snapshot === undefined ? null : recordingFor(name, assetBase);
      sources.set(name, {
        source: makeSource(name, new Map(Object.entries(values ?? {})), recorded, assetBase),
      });
    } catch {
      sources.set(name, invalidSource(name));
    }
  }
}

function invalidSource(name: string | null): SourceSelection {
  return {
    failure: {
      code: "invalid-source",
      message:
        name === null
          ? "The page declares no notebook sources."
          : `The page has invalid metadata for notebook source ${JSON.stringify(name)}.`,
    },
  };
}

export const selectSource: SelectSource = (requested) => {
  if (sources.size === 0) {
    return invalidSource(null);
  }
  if (requested !== null) {
    // The build trims a host's source name when it inspects the page.
    const name = requested.trim();
    return (
      sources.get(name) ?? {
        failure: {
          code: "unknown-source",
          message: `The page has no notebook source named ${JSON.stringify(name)}.`,
        },
      }
    );
  }
  if (sources.size === 1) {
    return sources.values().next().value ?? invalidSource(null);
  }
  return {
    failure: {
      code: "source-required",
      message: `Choose a notebook source: ${Array.from(sources.keys()).join(", ")}.`,
    },
  };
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
    ViewStream.layer.pipe(
      Layer.provide(
        Session.layer({
          baseUrl: viewRoot(),
          headers: Entry.headersOf(document.documentElement),
        }),
      ),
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
  sourceAttribute !== null || configurationOf(document) !== null
    ? null
    : {
        subscribe: (listener) => {
          if (records === null) {
            records =
              implicitRecording === null
                ? RenderRecords.live(viewRoot(), viewStream())
                : RenderRecords.recorded(implicitRecording(), new URL(document.baseURI));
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
    if (event.source !== window.parent || !isFrameShown(event.data) || stop !== null) {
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

const isFrameShown = (data: unknown): boolean =>
  typeof data === "object" && data !== null && "type" in data && data.type === Entry.FRAME_SHOWN;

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
