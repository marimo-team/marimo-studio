/**
 * The `marimo` output renderer: marimo's own `OutputRenderer` and plugins,
 * built unpatched from the pinned marimo frontend, so tables, charts,
 * controls, widgets, TeX, and layouts render as marimo renders them.
 *
 * Each mount renders into a shadow root on a child of the mount element,
 * with marimo's stylesheet adopted. The bundle loads on the first mount.
 * Controls and widgets send through `Widgets`, and the widget state and
 * messages it follows feed marimo's registries, so a control shows the
 * runtime's value whenever it mounts. A value the page just sent stays shown
 * until a read reports it, the runtime sends a newer one, or `CONFIRM_WAIT`
 * passes. When `Widgets` is not enabled, controls still respond locally, show
 * as disabled, and report `aria-disabled`. When it reaches some controls
 * alone, every other control shows so too.
 *
 * Theme the output with `--marimo-cell-*` custom properties on the host or
 * any ancestor. marimo's light or dark theme follows the page: a `dark` or
 * `light` class or `data-theme` on `<body>` or `<html>`, then the page's
 * `color-scheme`, then its background. `prefers-color-scheme` decides only
 * when the page declares `color-scheme: light dark`.
 *
 * @module
 */
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import * as Widgets from "@marimo-studio/notebook/Widgets";
import { Effect, Exit, FiberSet, Scope, Semaphore, Stream } from "effect";
import { SecureRandom } from "effect/crypto";

import type * as Bundle from "./internal/bundle.ts";
import type { LoadError } from "./internal/load.ts";
import type { Receipt } from "./internal/WidgetUpdates.ts";

import { load } from "./internal/load.ts";
import { WidgetUpdates } from "./internal/WidgetUpdates.ts";

/**
 * How long a value the page sent stays shown while no read confirms it.
 * After that, a different value a read reported meanwhile replaces it.
 */
export const CONFIRM_WAIT = "10 seconds";

/** Set on a mount's container while controls cannot reach a runtime. */
export const CONTROLS_UNAVAILABLE_ATTRIBUTE = "data-marimo-controls-unavailable";

/** Marks a mount's container, the one host in the sheet that is a block. */
const OUTPUT_ATTRIBUTE = "data-marimo-output";

// Studio's theme variables, mapped onto marimo's tokens. marimo's plugins
// copy this sheet into their own shadow roots, where `:host > .marimo` is the
// plugin's theme root, as it is the output's root here. Plugin hosts such as
// inline `marimo-tex` keep marimo's own display.
const FRAME = `
:host([${OUTPUT_ATTRIBUTE}]) { display: block; min-width: 0; }
:host > .marimo,
:host > .marimo > :is(.light, .dark) {
  --text-font: var(--marimo-cell-font, inherit);
  --heading-font: var(--marimo-cell-heading-font, var(--text-font));
  --background: var(--marimo-cell-background, transparent);
  --foreground: var(--marimo-cell-foreground, currentColor);
  --card: var(--marimo-cell-surface, Canvas);
  --card-foreground: var(--marimo-cell-foreground, CanvasText);
  --popover: var(--marimo-cell-surface, Canvas);
  --popover-foreground: var(--marimo-cell-foreground, CanvasText);
  --muted: var(--marimo-cell-muted, color-mix(in srgb, var(--marimo-cell-foreground, currentColor) 6%, transparent));
  --muted-foreground: var(--marimo-cell-muted-foreground, color-mix(in srgb, var(--marimo-cell-foreground, currentColor) 66%, transparent));
  --border: var(--marimo-cell-border-color, color-mix(in srgb, var(--marimo-cell-foreground, currentColor) 18%, transparent));
  --input: var(--marimo-cell-border-color, var(--border));
  /* Controls pair --primary with --primary-foreground text on one element,
     so currentColor would hide the fill. */
  --primary: var(--marimo-cell-accent, var(--marimo-cell-foreground, CanvasText));
  --primary-foreground: var(--marimo-cell-accent-foreground, Canvas);
  --secondary: var(--marimo-cell-muted, var(--muted));
  --secondary-foreground: var(--marimo-cell-foreground, currentColor);
  --accent: var(--marimo-cell-muted, var(--muted));
  --accent-foreground: var(--marimo-cell-accent, currentColor);
  --ring: var(--primary);
  --link: var(--marimo-cell-accent, inherit);
  --radius: var(--marimo-cell-radius, 3px);
}
:host > .marimo {
  width: 100%;
  min-width: 0;
  color: var(--marimo-cell-foreground, inherit);
  font-family: var(--marimo-cell-font, inherit);
  background: transparent;
}
.output { margin: 0; max-width: 100%; }
.markdown.prose {
  color: inherit;
  font-size: var(--marimo-cell-font-size, 1rem);
  max-width: var(--marimo-cell-content-width, none);
}
.output > .markdown > :first-child { margin-block-start: 0; }
.output > .markdown > :last-child { margin-block-end: 0; }
:is(marimo-ui-element, img, video, .vega-embed, .js-plotly-plot) { max-width: 100%; }
:host([${CONTROLS_UNAVAILABLE_ATTRIBUTE}]) marimo-ui-element,
marimo-ui-element[${CONTROLS_UNAVAILABLE_ATTRIBUTE}] {
  cursor: not-allowed;
  opacity: 0.6;
}
/* On touch screens a field takes a thumb, and 16px text keeps iOS from
   zooming the page on focus. The attribute selector in :is() outranks
   marimo's single-class utilities such as h-6 and text-sm. */
@media (pointer: coarse) {
  :is(select, select[class], textarea, textarea[class],
    input:not([type="checkbox"], [type="radio"], [type="range"], [type="hidden"])[class],
    input:not([type="checkbox"], [type="radio"], [type="range"], [type="hidden"])) {
    min-height: 44px;
    font-size: 16px;
  }
  /* WebKit's iOS theme replaces a closed select's min-height with its own. */
  :is(select, select[class]):not([multiple], [size]) {
    height: 44px;
  }
}
`;

let frame: CSSStyleSheet | undefined;
const frameSheet = () => {
  if (frame === undefined) {
    frame = new CSSStyleSheet();
    frame.replaceSync(FRAME);
  }
  return frame;
};

const same = (left: OutputRenderer.Media, right: OutputRenderer.Media) =>
  left.mimetype === right.mimetype &&
  left.data === right.data &&
  left.metadata?.width === right.metadata?.width &&
  left.metadata?.height === right.metadata?.height;

const markUnavailable = (root: ShadowRoot, reached: ReadonlySet<string> | null) => {
  for (const control of root.querySelectorAll("marimo-ui-element:not([aria-disabled])")) {
    if (reached?.has(control.getAttribute("object-id") ?? "")) {
      continue;
    }
    control.setAttribute("role", "group");
    control.setAttribute("aria-disabled", "true");
    control.setAttribute(CONTROLS_UNAVAILABLE_ATTRIBUTE, "");
  }
};

/** Whether `copy` holds the same rules as `sheet`, as marimo copies them. */
const copies = (copy: CSSStyleSheet, sheet: CSSStyleSheet) =>
  copy.cssRules.length === sheet.cssRules.length &&
  copy.cssRules[0]?.cssText === sheet.cssRules[0]?.cssText;

/**
 * Give every marimo plugin root under `root` the `sheets` it lacks, now and as
 * plugins mount. marimo's plugins copy the document's stylesheets when they
 * are constructed, and WebKit can leave `document.styleSheets` stale while a
 * page stylesheet is still loading, so an early plugin may miss Studio's.
 */
const styleNested = (root: ShadowRoot, sheets: ReadonlyArray<CSSStyleSheet>) => {
  const seen = new WeakSet<ShadowRoot>();
  const style = (element: Element) => {
    const nested = element.shadowRoot;
    if (nested === null || seen.has(nested) || !element.localName.startsWith("marimo-")) {
      return;
    }
    seen.add(nested);
    const adopted = nested.adoptedStyleSheets;
    const missing = sheets.filter((sheet) => !adopted.some((copy) => copies(copy, sheet)));
    if (missing.length > 0) {
      nested.adoptedStyleSheets = [...missing, ...adopted];
    }
    observer.observe(nested, { childList: true, subtree: true });
    visit(nested);
  };
  const visit = (node: ParentNode) => {
    if (node instanceof Element) {
      style(node);
    }
    for (const element of node.querySelectorAll("*")) {
      style(element);
    }
  };
  const observer = new MutationObserver((records) => {
    for (const record of records) {
      for (const added of record.addedNodes) {
        if (added instanceof Element) {
          visit(added);
        }
      }
    }
  });
  observer.observe(root, { childList: true, subtree: true });
  visit(root);
  return observer;
};

/** The runtime the registries follow, and the edits the page sent to it. */
interface Followed {
  readonly runtimeId: string | null;
  readonly updates: WidgetUpdates;
}

/** The document-level resources a loaded bundle holds until the scope closes. */
const prepare = Effect.fnUntraced(function* (
  loading: Effect.Effect<Bundle.Loaded, LoadError, Scope.Scope>,
  widgets: Widgets.Interface,
  random: SecureRandom.SecureRandom["Service"],
) {
  const loaded = yield* loading;
  const scope = yield* Effect.scope;
  // Closing the scope interrupts the sends marimo's plugins started.
  const run = yield* FiberSet.makeRuntimePromise();
  yield* Effect.acquireRelease(
    Effect.sync(() => {
      const element = document.createElement("style");
      element.title = "marimo-studio-frame";
      element.textContent = FRAME;
      document.head.append(element);
      return element;
    }),
    (element) => Effect.sync(() => element.remove()),
  );

  const lock = yield* Semaphore.make(1);
  let followed: Followed = { runtimeId: null, updates: new WidgetUpdates() };
  const apply = (notifications: ReadonlyArray<Bundle.Notification>) =>
    Effect.forEach(
      notifications,
      (notification) =>
        Effect.promise(() => session.apply(notification)).pipe(
          Effect.catchCause((cause) => Effect.logWarning("A widget message did not apply.", cause)),
        ),
      // Widget messages apply in the order the kernel sent them.
      { concurrency: 1, discard: true },
    );
  const settle = (local: WidgetUpdates, release: () => ReadonlyArray<Bundle.Notification>) =>
    lock.withPermit(
      Effect.suspend(() => (followed.updates === local ? apply(release()) : Effect.void)),
    );
  const send = (request: Bundle.Request, key: string) =>
    Effect.suspend(() => {
      const local = followed.updates;
      const receipt: Receipt | null = local.begin(request, key);
      return widgets.send(request, key).pipe(
        Effect.tapError(() => (receipt === null ? Effect.void : settle(local, receipt.reject))),
        Effect.tap(() =>
          receipt === null
            ? Effect.void
            : Effect.forkIn(Effect.delay(settle(local, receipt.expire), CONFIRM_WAIT), scope),
        ),
        Effect.asVoid,
      );
    });

  const session: Bundle.Session = yield* Effect.acquireRelease(
    Effect.sync(() =>
      loaded.bundle.connect({
        // A failed send rejects with its error, which marimo's plugins catch.
        send: (request, key) =>
          run(
            Effect.flatMap(key === undefined ? random.uuidV4() : Effect.succeed(key), (key) =>
              send(request, key),
            ),
          ),
      }),
    ),
    (session) => Effect.sync(() => session.disconnect()),
  );

  yield* Effect.forkScoped(
    Stream.runForEach(widgets.messages, (event) =>
      lock.withPermit(
        Effect.suspend(() => {
          if (event._tag === "Synced") {
            if (event.state.runtime_id !== followed.runtimeId) {
              if (followed.runtimeId !== null) {
                session.clear();
              }
              followed = { runtimeId: event.state.runtime_id, updates: new WidgetUpdates() };
            }
            return apply(followed.updates.sync(event.state));
          }
          const call = event.requestId;
          if (call !== null) {
            return Effect.sync(() => session.resolve(call, event.message));
          }
          if (event.runtimeId !== followed.runtimeId) {
            return Effect.void;
          }
          const change = followed.updates.receive(event.message);
          return change === null ? Effect.void : apply([change]);
        }),
      ),
    ),
  );
  return loaded;
});

/**
 * The adapter over `loading`, which acquires the bundle on the first mount and
 * defaults to the bundle served beside the page runtime. Its resources last
 * until the scope that ran `make` closes.
 *
 * marimo's registries and request client are page globals: a page shows one
 * notebook, so one adapter per page owns them.
 */
export const make = Effect.fnUntraced(function* (
  loading: Effect.Effect<Bundle.Loaded, LoadError, Scope.Scope> = load,
): Effect.fn.Return<
  OutputRenderer.Interface,
  never,
  Widgets.Service | SecureRandom.SecureRandom | Scope.Scope
> {
  const widgets = yield* Widgets.Service;
  const random = yield* SecureRandom.SecureRandom;
  const scope = yield* Effect.scope;
  // The first mount's run can stop partway, when every mount waiting on it
  // leaves. Its resources live in a scope of their own that closes then, so
  // the next mount's run starts from none.
  const prepared = yield* Effect.cached(
    Effect.uninterruptibleMask((restore) =>
      Effect.gen(function* () {
        const resources = yield* Scope.fork(scope);
        return yield* restore(prepare(loading, widgets, random)).pipe(
          Scope.provide(resources),
          Effect.onExit((exit) =>
            Exit.isFailure(exit) ? Scope.close(resources, exit) : Effect.void,
          ),
        );
      }),
    ),
  );

  return OutputRenderer.Service.of({
    mount: (element, media) =>
      Effect.gen(function* () {
        const { bundle, sheet } = yield* Effect.orDie(prepared);
        const container = yield* Effect.acquireRelease(
          Effect.sync(() => {
            const container = document.createElement("div");
            container.setAttribute(OUTPUT_ATTRIBUTE, "");
            element.append(container);
            return container;
          }),
          (container) => Effect.sync(() => container.remove()),
        );
        const root = container.attachShadow({ mode: "open" });
        root.adoptedStyleSheets = [sheet, frameSheet()];
        if (!widgets.enabled || widgets.controls !== null) {
          const reached = widgets.enabled ? widgets.controls : null;
          if (reached === null) {
            container.setAttribute(CONTROLS_UNAVAILABLE_ATTRIBUTE, "");
          }
          yield* Effect.acquireRelease(
            Effect.sync(() => {
              const observer = new MutationObserver(() => markUnavailable(root, reached));
              observer.observe(root, { childList: true, subtree: true });
              return observer;
            }),
            (observer) => Effect.sync(() => observer.disconnect()),
          );
        }
        yield* Effect.acquireRelease(
          Effect.sync(() => styleNested(root, root.adoptedStyleSheets)),
          (observer) => Effect.sync(() => observer.disconnect()),
        );
        const view = yield* Effect.acquireRelease(
          Effect.sync(() => bundle.render(root, media)),
          (view) => Effect.sync(() => view.unmount()),
        );
        let shown = media;
        return {
          replace: (next) =>
            Effect.sync(() => {
              if (same(shown, next)) {
                return;
              }
              shown = next;
              view.update(next);
            }),
        };
      }),
  });
});
