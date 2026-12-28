/**
 * The `marimo` output renderer: marimo's own `OutputRenderer` and plugins,
 * built unpatched from marimo's frontend, so tables, charts,
 * controls, widgets, TeX, and layouts render as marimo renders them.
 *
 * Each mount renders into a shadow root on a child of the mount element,
 * with marimo's stylesheet adopted. The bundle loads on the first mount.
 * Controls and widgets send through `Widgets`, and the widget state and
 * messages it follows feed marimo's registries, so a control shows the
 * runtime's value whenever it mounts. A value the page just sent stays shown
 * while the runtime catches up on it. Another writer's value replaces it once
 * the host answers the send, and `CONFIRM_WAIT` after that answer the control
 * shows the value the runtime last reported. A widget that mounts with a
 * model the page holds no state of, as after its cell ran again, or that
 * comes to hold another widget, has the widget state read again. While their requests cannot
 * reach the runtime, controls render as marimo renders a control made with
 * `disabled=True`, report `aria-disabled`, and ignore pointer and keyboard
 * input. Assistive technology still reads each control's label and value.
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
import { Effect, Exit, FiberSet, Option, Schema, Scope, Semaphore, Stream } from "effect";
import { SecureRandom } from "effect/crypto";

import type * as Bundle from "./internal/bundle.ts";
import type { LoadError } from "./internal/load.ts";
import type { Receipt } from "./internal/WidgetUpdates.ts";

import { scopedMedia, scopedNotification } from "./internal/assetUrls.ts";
import * as Frame from "./internal/frame.ts";
import { load, loadIn } from "./internal/load.ts";
import { WidgetUpdates } from "./internal/WidgetUpdates.ts";

/**
 * How long after the host answers a send its value stays shown while no read
 * confirms it. After that, a different value a read reported since the edit
 * replaces it.
 */
export const CONFIRM_WAIT = "10 seconds";

/** Set on a mount's container while controls cannot reach a runtime. */
export const CONTROLS_UNAVAILABLE_ATTRIBUTE = "data-marimo-controls-unavailable";

/**
 * The input a disabled control ignores. `Tab` keeps moving focus, and a
 * pointer or wheel still scrolls the page.
 */
const REFUSED_INPUT = [
  "beforeinput",
  "click",
  "dblclick",
  "drop",
  "keydown",
  "mousedown",
  "paste",
  "pointerdown",
];

/** The attribute marimo's plugins read for `disabled=True`. */
const DISABLED_ATTRIBUTE = "data-disabled";

/** The ARIA roles of the parts of a control a reader operates. */
const WIDGET_ROLES: ReadonlySet<string> = new Set([
  "button",
  "checkbox",
  "combobox",
  "listbox",
  "option",
  "radio",
  "searchbox",
  "slider",
  "spinbutton",
  "switch",
  "tab",
  "textbox",
]);

/**
 * The `marimo-ui-element` that holds `element`, across shadow roots. An
 * isolated output lives in a frame, whose window has constructors of its own.
 */
const controlOf = (element: Element): Element | null => {
  const { Element, ShadowRoot } = element.ownerDocument.defaultView ?? window;
  let node: Node | null = element;
  while (node !== null) {
    if (node instanceof Element && node.localName === "marimo-ui-element") {
      return node;
    }
    const root = node.getRootNode();
    node = node.parentNode ?? (root instanceof ShadowRoot ? root.host : null);
  }
  return null;
};

const ModelId = Schema.fromJsonString(Schema.String);
const ModelRef = Schema.fromJsonString(Schema.Struct({ model_id: Schema.String }));

/** The attributes in which marimo names the widget model an element shows. */
const MODEL_ATTRIBUTES = ["data-model-id", "data-initial-value"];

/** The widget model that marimo's plugin `element` shows, or null when it shows none. */
const modelOf = (element: Element): string | null => {
  switch (element.localName) {
    case "marimo-anywidget":
      return Option.getOrNull(
        Schema.decodeUnknownOption(ModelId)(element.getAttribute("data-model-id")),
      );
    case "marimo-mpl-interactive":
      return Option.match(
        Schema.decodeUnknownOption(ModelRef)(element.getAttribute("data-initial-value")),
        { onNone: () => null, onSome: (value) => value.model_id },
      );
    default:
      return null;
  }
};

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
  /* A page without an accent gets marimo's own, from the layer below. Each
     --page-* color is valid only with an accent, whose share in it is 0%. */
  --page-canvas: color-mix(in srgb, Canvas, var(--marimo-cell-accent) 0%);
  --page-muted: color-mix(in srgb, var(--muted), var(--marimo-cell-accent) 0%);
  --page-card: color-mix(in srgb, var(--card), var(--marimo-cell-accent) 0%);
  --primary: var(--marimo-cell-accent, revert-layer);
  --primary-foreground: var(--marimo-cell-accent-foreground, var(--page-canvas, revert-layer));
  --secondary: var(--marimo-cell-muted, var(--muted));
  --secondary-foreground: var(--marimo-cell-foreground, currentColor);
  --accent: var(--marimo-cell-muted, var(--page-muted, revert-layer));
  --accent-foreground: var(--marimo-cell-accent, revert-layer);
  --ring: var(--primary);
  --link: var(--marimo-cell-accent, inherit);
  --radius: var(--marimo-cell-radius, 3px);
}
.marimo [role="slider"] {
  --accent: var(--marimo-cell-muted, var(--page-card, inherit));
}
/* marimo's light sliders take their fill, border, and hover colors from two
   blues in place of --primary. */
:host(:is(marimo-slider, marimo-range-slider)) > .marimo {
  --page-hover: color-mix(in srgb, var(--marimo-cell-accent), white);
  --color-blue-500: var(--marimo-cell-accent, inherit);
  --color-blue-300: var(--page-hover, inherit);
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

const styleFrame = (document: Document) =>
  Effect.acquireRelease(
    Effect.sync(() => {
      const element = document.createElement("style");
      element.title = "marimo-studio-frame";
      element.textContent = FRAME;
      document.head.append(element);
      const sheet = new (document.defaultView ?? window).CSSStyleSheet();
      sheet.replaceSync(FRAME);
      return { element, sheet };
    }),
    ({ element }) => Effect.sync(() => element.remove()),
  );

const same = (left: OutputRenderer.Media, right: OutputRenderer.Media) =>
  left.mimetype === right.mimetype &&
  left.data === right.data &&
  left.metadata?.width === right.metadata?.width &&
  left.metadata?.height === right.metadata?.height;

/** Whether `copy` holds the same rules as `sheet`, as marimo copies them. */
const copies = (copy: CSSStyleSheet, sheet: CSSStyleSheet) =>
  copy.cssRules.length === sheet.cssRules.length &&
  copy.cssRules[0]?.cssText === sheet.cssRules[0]?.cssText;

/**
 * Follow controls, widget models, and styles through marimo's plugin shadow
 * roots, calling `shows` with each model an element shows. WebKit can leave
 * `document.styleSheets` stale while a stylesheet is loading, so an early
 * plugin may miss Studio's sheet when it copies the document's.
 */
const followOutput = (
  root: ShadowRoot,
  container: HTMLElement,
  shows: (modelId: string) => void,
) => {
  const Element = root.ownerDocument.defaultView?.Element ?? window.Element;
  const sheets = root.adoptedStyleSheets;
  const seen = new WeakSet<ShadowRoot>();
  const marked = new WeakMap<EventTarget, ReadonlyArray<string>>();
  // Each plugin element this adapter disabled, with the `data-disabled` it had.
  const disabled = new WeakMap<Element, string | null>();
  // The widget-role elements this adapter marked `aria-disabled`.
  const exposed = new WeakSet<Element>();
  let writes: Widgets.Writes = null;
  // marimo's plugins re-read their `data-*` attributes when one changes, and
  // `data-disabled` is the attribute marimo writes for `disabled=True`.
  const disable = (element: Element, on: boolean) => {
    const previous = disabled.get(element);
    if (on && previous === undefined) {
      disabled.set(element, element.getAttribute(DISABLED_ATTRIBUTE));
      element.setAttribute(DISABLED_ATTRIBUTE, "true");
    } else if (!on && previous !== undefined) {
      disabled.delete(element);
      if (previous === null) {
        element.removeAttribute(DISABLED_ATTRIBUTE);
      } else {
        element.setAttribute(DISABLED_ATTRIBUTE, previous);
      }
    }
  };
  // A disabled plugin can still report a widget role, such as a slider
  // thumb, as enabled, so mark it for assistive technology.
  const expose = (element: Element) => {
    const control = controlOf(element);
    const refused = control !== null && marked.has(control);
    if (
      refused &&
      !element.hasAttribute("aria-disabled") &&
      !("disabled" in element && element.disabled === true)
    ) {
      element.setAttribute("aria-disabled", "true");
      exposed.add(element);
    } else if (!refused && exposed.has(element)) {
      element.removeAttribute("aria-disabled");
      exposed.delete(element);
    }
  };
  const mark = (control: Element) => {
    const element = control.firstElementChild;
    const plugin = element?.localName;
    const id = control.getAttribute("object-id") ?? "";
    // These plugins wrap content, which can include links and other controls.
    const passive = plugin === undefined || plugin === "marimo-lazy" || plugin === "marimo-routes";
    const allowed =
      writes !== null &&
      (writes.controls === null || (plugin !== "marimo-anywidget" && writes.controls.has(id)));
    const owned = marked.get(control);
    if (element !== null) {
      disable(element, !passive && !allowed && plugin !== "marimo-anywidget");
    }
    if (passive || allowed) {
      if (owned !== undefined) {
        for (const attribute of owned) {
          control.removeAttribute(attribute);
        }
        marked.delete(control);
      }
    } else if (owned === undefined) {
      const attributes = Object.entries({
        role: "group",
        "aria-disabled": "true",
        [CONTROLS_UNAVAILABLE_ATTRIBUTE]: "",
      }).filter(([name]) => !control.hasAttribute(name));
      for (const [name, value] of attributes) {
        control.setAttribute(name, value);
      }
      marked.set(
        control,
        attributes.map(([name]) => name),
      );
    }
  };
  const showModel = (element: Element) => {
    const model = modelOf(element);
    if (model !== null) {
      shows(model);
    }
  };
  const visitElement = (element: Element) => {
    if (element.localName === "marimo-ui-element") {
      mark(element);
    } else if (WIDGET_ROLES.has(element.getAttribute("role") ?? "")) {
      expose(element);
    }
    showModel(element);
    const nested = element.shadowRoot;
    if (nested === null || !element.localName.startsWith("marimo-")) {
      return;
    }
    if (!seen.has(nested)) {
      seen.add(nested);
      const adopted = nested.adoptedStyleSheets ?? [];
      const missing = sheets.filter((sheet) => !adopted.some((copy) => copies(copy, sheet)));
      if (missing.length > 0) {
        nested.adoptedStyleSheets = [...missing, ...adopted];
      }
      observe(nested);
    }
    visit(nested);
  };
  const visit = (node: ParentNode) => {
    if (node instanceof Element) {
      visitElement(node);
    }
    for (const element of node.querySelectorAll("*")) {
      visitElement(element);
    }
  };
  const observer = new MutationObserver((records) => {
    for (const record of records) {
      if (record.target instanceof Element) {
        if (record.target.localName === "marimo-ui-element") {
          mark(record.target);
        } else if (record.type === "attributes") {
          showModel(record.target);
        }
      }
      for (const added of record.addedNodes) {
        if (added instanceof Element) {
          visit(added);
        }
      }
    }
  });
  const observe = (root: ShadowRoot) =>
    observer.observe(root, {
      childList: true,
      subtree: true,
      attributeFilter: ["object-id", ...MODEL_ATTRIBUTES],
    });
  observe(root);
  // Composed input from a plugin's shadow root passes this root in the
  // capture phase, before any listener inside the control.
  const refuse = (event: Event) => {
    if (event.type === "keydown" && "key" in event && event.key === "Tab") {
      return;
    }
    if (event.composedPath().some((node) => marked.has(node))) {
      event.preventDefault();
      event.stopPropagation();
    }
  };
  for (const type of REFUSED_INPUT) {
    root.addEventListener(type, refuse, { capture: true });
  }
  return {
    access: (access: Widgets.Writes) => {
      writes = access;
      container.toggleAttribute(CONTROLS_UNAVAILABLE_ATTRIBUTE, writes === null);
      visit(root);
    },
    disconnect: () => {
      observer.disconnect();
      for (const type of REFUSED_INPUT) {
        root.removeEventListener(type, refuse, { capture: true });
      }
    },
  };
};

/** The runtime the registries follow, and the edits the page sent to it. */
interface Followed {
  readonly phase: "following" | "paused";
  readonly runtimeId: string | null;
  readonly updates: WidgetUpdates;
}

/** Follow one runtime and keep the renderers attached to it in sync. */
const follow = Effect.fnUntraced(function* (
  widgets: Widgets.Interface,
  random: SecureRandom.SecureRandom["Service"],
  assetBase: URL | null,
) {
  const scope = yield* Effect.scope;
  // Closing the scope interrupts the sends marimo's plugins started.
  const run = yield* FiberSet.makeRuntimePromise();
  const fork = yield* FiberSet.makeRuntime();
  const lock = yield* Semaphore.make(1);
  const sessions = new Set<Bundle.Session>();
  const listeners = new Set<(writes: Widgets.Writes) => void>();
  let access: Widgets.Writes = null;
  let writes: Widgets.Writes = null;
  let followed: Followed = { phase: "following", runtimeId: null, updates: new WidgetUpdates() };
  const reportWrites = () => {
    const next = followed.phase === "paused" ? null : access;
    if (next !== writes) {
      writes = next;
      for (const listener of listeners) {
        listener(writes);
      }
    }
  };
  const apply = (session: Bundle.Session, notifications: ReadonlyArray<Bundle.Notification>) =>
    Effect.forEach(
      notifications,
      (notification) =>
        Effect.suspend(() =>
          sessions.has(session)
            ? Effect.promise(() =>
                session.apply(
                  assetBase === null ? notification : scopedNotification(notification, assetBase),
                ),
              )
            : Effect.void,
        ).pipe(
          Effect.catchCause((cause) =>
            sessions.has(session)
              ? Effect.logWarning("A widget message did not apply.", cause)
              : Effect.void,
          ),
        ),
      // Widget messages apply in the order the kernel sent them.
      { concurrency: 1, discard: true },
    );
  const broadcast = (notifications: ReadonlyArray<Bundle.Notification>, origin?: Bundle.Session) =>
    Effect.forEach(
      [...sessions],
      (session) => (session === origin ? Effect.void : apply(session, notifications)),
      { concurrency: "unbounded", discard: true },
    );
  const closeWrites = () => {
    for (const session of sessions) {
      session.rejectCalls();
    }
    return broadcast(followed.updates.cancel());
  };
  const settle = (local: WidgetUpdates, release: () => ReadonlyArray<Bundle.Notification>) =>
    lock.withPermit(
      Effect.suspend(() => (followed.updates === local ? broadcast(release()) : Effect.void)),
    );
  const send = (
    session: Bundle.Session,
    request: Bundle.Request,
    key: string,
    access: Widgets.Writes,
    local: WidgetUpdates,
    previous: Bundle.ControlValues | undefined,
  ) =>
    Effect.gen(function* () {
      const { receipt, submit } = yield* lock.withPermit(
        Effect.gen(function* () {
          if (!sessions.has(session)) {
            return yield* Effect.interrupt;
          }
          if (access !== writes || local !== followed.updates || !Widgets.allows(access, request)) {
            return yield* Widgets.WidgetsError.make({
              reason: "unavailable",
              message: "Controls are not available on this page.",
            });
          }
          const receipt: Receipt | null = local.begin(request, key, previous);
          const submit = widgets.send(request, key, access);
          if (assetBase !== null) {
            yield* broadcast(local.preview(request), session);
          }
          return { receipt, submit };
        }),
      );
      yield* submit.pipe(
        Effect.tapError(() => (receipt === null ? Effect.void : settle(local, receipt.reject))),
        Effect.tap(() =>
          receipt === null
            ? Effect.void
            : settle(local, receipt.answer).pipe(
                Effect.andThen(
                  Effect.forkIn(Effect.delay(settle(local, receipt.expire), CONFIRM_WAIT), scope),
                ),
              ),
        ),
      );
    });

  yield* Effect.forkScoped(
    Stream.runForEach(widgets.messages, (event) =>
      lock.withPermit(
        Effect.suspend(() => {
          switch (event._tag) {
            case "Access": {
              const previous = writes;
              access = event.writes;
              reportWrites();
              return previous !== null && previous !== writes ? closeWrites() : Effect.void;
            }
            case "Reset":
              followed = { ...followed, phase: "paused" };
              reportWrites();
              return closeWrites();
            case "Synced": {
              const refresh =
                followed.phase === "paused" ||
                (followed.runtimeId !== null && event.state.runtime_id !== followed.runtimeId);
              if (refresh) {
                followed = { ...followed, phase: "paused" };
                reportWrites();
                for (const session of sessions) {
                  session.clear();
                }
              }
              const updates = refresh ? new WidgetUpdates() : followed.updates;
              followed = { phase: "following", runtimeId: event.state.runtime_id, updates };
              return broadcast(updates.sync(event.state)).pipe(
                Effect.andThen(
                  Effect.sync(() => {
                    if (refresh) {
                      for (const session of sessions) {
                        session.refresh();
                      }
                    }
                    reportWrites();
                  }),
                ),
              );
            }
            case "Message": {
              if (
                followed.phase === "paused" ||
                (followed.runtimeId !== null && event.runtimeId !== followed.runtimeId)
              ) {
                return Effect.void;
              }
              if (event.requestId !== null) {
                for (const session of sessions) {
                  session.resolve(event.requestId, event.message);
                }
                return Effect.void;
              }
              if (followed.runtimeId === null) {
                return Effect.void;
              }
              const { updates } = followed;
              const change = updates.receive(event.message);
              return Effect.andThen(
                change === null ? Effect.void : broadcast([change]),
                updates.lacks(event.message) ? widgets.refresh : Effect.void,
              );
            }
          }
        }),
      ),
    ),
    { startImmediately: true },
  );
  const attach = (bundle: Bundle.Bundle, themeDocument?: Document) =>
    lock.withPermit(
      Effect.gen(function* () {
        if (scope.state._tag === "Closed") {
          return yield* Effect.interrupt;
        }
        const session: Bundle.Session = yield* Effect.acquireRelease(
          Effect.sync(() => {
            const session = bundle.connect({
              themeDocument,
              // A failed send rejects with its error, which marimo's plugins catch.
              send: (request, key, previous) => {
                const access = writes;
                const local = followed.updates;
                return run(
                  Effect.flatMap(key === undefined ? random.uuidV4() : Effect.succeed(key), (key) =>
                    send(session, request, key, access, local, previous),
                  ),
                );
              },
            });
            sessions.add(session);
            return session;
          }),
          (session) =>
            Effect.sync(() => {
              sessions.delete(session);
              session.disconnect();
            }),
        );
        yield* apply(session, followed.updates.visible());
      }),
    );
  return {
    attach,
    /** Read the state of the mounted model `id` when the page holds none. */
    shows: (id: string) => {
      if (!followed.updates.holds(id)) {
        fork(widgets.refresh);
      }
    },
    watch: (listener: (writes: Widgets.Writes) => void) => {
      listeners.add(listener);
      listener(writes);
      return () => listeners.delete(listener);
    },
  };
});

interface Isolated {
  readonly isolated: true;
  readonly assetBase: URL;
}

/**
 * Use `make()` for a page with one notebook. Use `make({ isolated: true,
 * assetBase })` per notebook on a multi-notebook page.
 *
 * `assetBase` is the same-origin source directory, with a trailing slash.
 * Each native output gets a browser frame so its event handlers and custom
 * elements share a document. Frames share the source's widget state and use
 * its request channel. The adapter releases them when its scope closes.
 */
export const make = Effect.fnUntraced(function* (
  options: Isolated | Effect.Effect<Bundle.Loaded, LoadError, Scope.Scope> = load,
): Effect.fn.Return<
  OutputRenderer.Interface,
  never,
  Widgets.Service | SecureRandom.SecureRandom | Scope.Scope
> {
  const widgets = yield* Widgets.Service;
  const random = yield* SecureRandom.SecureRandom;
  const scope = yield* Effect.scope;
  const isolated = "isolated" in options;
  // The first mount's run can stop partway, when every mount waiting on it
  // leaves. Its resources live in a scope of their own that closes then, so
  // the next mount's run starts from none.
  const prepared = yield* Effect.cached(
    Effect.uninterruptibleMask((restore) =>
      Effect.gen(function* () {
        const resources = yield* Scope.fork(scope);
        return yield* restore(
          Effect.gen(function* () {
            if (isolated) {
              return { channel: yield* follow(widgets, random, options.assetBase) } as const;
            }
            const loaded = yield* options;
            const { sheet: frame } = yield* styleFrame(document);
            const channel = yield* follow(widgets, random, null);
            yield* channel.attach(loaded.bundle);
            return { ...loaded, channel, frame } as const;
          }),
        ).pipe(
          Scope.provide(resources),
          Effect.onExit((exit) =>
            Exit.isFailure(exit) ? Scope.close(resources, exit) : Effect.void,
          ),
        );
      }),
    ),
  );

  const mount = (element: HTMLElement, media: Bundle.Media) =>
    Effect.gen(function* () {
      const preparedRenderer = yield* Effect.orDie(prepared);
      const embedded = isolated
        ? yield* Effect.orDie(Frame.open(element, options.assetBase))
        : null;
      const document = embedded?.document ?? element.ownerDocument;
      const loaded =
        "frame" in preparedRenderer
          ? preparedRenderer
          : yield* Effect.orDie(loadIn(document, true));
      const frame =
        "frame" in preparedRenderer ? preparedRenderer.frame : (yield* styleFrame(document)).sheet;
      if (!("frame" in preparedRenderer)) {
        yield* preparedRenderer.channel.attach(loaded.bundle, element.ownerDocument);
      }
      const target = embedded?.document.body ?? element;
      const container = yield* Effect.acquireRelease(
        Effect.sync(() => {
          const container = document.createElement("div");
          container.setAttribute(OUTPUT_ATTRIBUTE, "");
          target.append(container);
          return container;
        }),
        (container) => Effect.sync(() => container.remove()),
      );
      const root = container.attachShadow({ mode: "open" });
      root.adoptedStyleSheets = [loaded.sheet, frame];
      if (embedded !== null) {
        yield* Effect.acquireRelease(
          Effect.sync(() => Frame.followLayout(embedded.frame, container, element)),
          (stop) => Effect.sync(() => stop?.()),
        );
      }
      const withinSource = (media: Bundle.Media) =>
        isolated ? scopedMedia(media, document) : media;
      yield* Effect.acquireRelease(
        Effect.sync(() => {
          const output = followOutput(root, container, preparedRenderer.channel.shows);
          const stop = preparedRenderer.channel.watch(output.access);
          return () => {
            stop();
            output.disconnect();
          };
        }),
        (stop) => Effect.sync(stop),
      );
      const view = yield* Effect.acquireRelease(
        Effect.sync(() => loaded.bundle.render(root, withinSource(media))),
        (view) => Effect.sync(() => view.unmount()),
      );
      let shown = media;
      return {
        replace: (next: Bundle.Media) =>
          Effect.sync(() => {
            if (same(shown, next)) {
              return;
            }
            shown = next;
            view.update(withinSource(next));
          }),
      };
    });
  return OutputRenderer.Service.of({
    mount: (element, media) =>
      isolated
        ? Effect.gen(function* () {
            if (scope.state._tag === "Closed") {
              return yield* Effect.interrupt;
            }
            const lifetime = yield* Scope.fork(scope);
            yield* Effect.addFinalizer((exit) => Scope.close(lifetime, exit));
            return yield* mount(element, media).pipe(
              Scope.provide(lifetime),
              Effect.onExit((exit) =>
                Exit.isFailure(exit) ? Scope.close(lifetime, exit) : Effect.void,
              ),
            );
          })
        : mount(element, media),
  });
});
