import type * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";

import { describe, it } from "@effect/vitest";
import * as Widgets from "@marimo-studio/notebook/Widgets";
import * as Overlay from "@marimo-studio/protocol/experimental/Widgets";
import { Deferred, Effect, Exit, Fiber, Layer, Queue, Schema, Scope, Stream } from "effect";
import { SecureRandom } from "effect/crypto";
import { TestClock } from "effect/testing";
import { expect } from "vite-plus/test";

import type * as Bundle from "../src/internal/bundle.ts";

import * as Marimo from "../src/Marimo.ts";

const SLIDER =
  "<marimo-ui-element object-id='Xref-0'><marimo-slider data-initial-value='10'></marimo-slider></marimo-ui-element>";

/**
 * The input that reaches a control's plugin, of an arrow key, `Tab`, a
 * pointer press, and a click dispatched inside it.
 */
const reached = (control: Element | null | undefined) => {
  const plugin = control?.firstElementChild;
  if (plugin === null || plugin === undefined) {
    throw new Error("Expected a control with a plugin.");
  }
  const view = plugin.ownerDocument.defaultView ?? window;
  const received: Array<string> = [];
  const record = (event: Event) =>
    received.push(event instanceof view.KeyboardEvent ? event.key : event.type);
  const init = { bubbles: true, cancelable: true, composed: true };
  const inputs = [
    new view.KeyboardEvent("keydown", { ...init, key: "ArrowRight" }),
    new view.KeyboardEvent("keydown", { ...init, key: "Tab" }),
    new view.MouseEvent("mousedown", init),
    new view.MouseEvent("click", init),
  ];
  for (const event of inputs) {
    plugin.addEventListener(event.type, record);
    plugin.dispatchEvent(event);
    plugin.removeEventListener(event.type, record);
  }
  return received;
};

/**
 * A bundle that writes media into its root as HTML and logs what it is asked
 * to do. `applied` receives each notification the adapter applies, in order.
 */
const fakeBundle = Effect.gen(function* () {
  const log: Array<string> = [];
  const applied = yield* Queue.unbounded<Bundle.Notification>();
  let client: Bundle.Client | null = null;
  let loads = 0;
  const bundle: Bundle.Bundle = {
    connect: (connected) => {
      client = connected;
      log.push("connect");
      return {
        apply: async (notification) => {
          log.push("apply");
          Queue.offerUnsafe(applied, notification);
        },
        resolve: (call, result) => {
          log.push(`resolve ${call}`);
          Queue.offerUnsafe(applied, result);
        },
        rejectCalls: () => log.push("reject calls"),
        clear: () => log.push("clear"),
        set: () => Effect.void,
        refresh: () => log.push("refresh"),
        disconnect: () => {
          client = null;
          log.push("disconnect");
        },
      };
    },
    render: (root, media) => {
      root.innerHTML = media.data;
      log.push(`render ${media.data}`);
      return {
        update: (next) => {
          root.innerHTML = next.data;
          log.push(`update ${next.data}`);
        },
        unmount: () => {
          root.replaceChildren();
          log.push("unmount");
        },
      };
    },
  };
  const loading = Effect.sync(() => {
    loads += 1;
    return { bundle, sheet: new CSSStyleSheet() };
  });
  return {
    log,
    applied,
    loading,
    loads: () => loads,
    client: () => {
      if (client === null) {
        throw new Error("The bundle is not connected.");
      }
      return client;
    },
  };
});

type Fake = Effect.Success<typeof fakeBundle>;

const html = (data: string): OutputRenderer.Media => ({ mimetype: "text/html", data });

/** An adapter over `loading`, by default `fake`'s bundle, until the scope closes. */
const adapter = (
  fake: Fake,
  widgets: Layer.Layer<Widgets.Service> = Widgets.unavailable,
  loading: Effect.Effect<Bundle.Loaded, never, Scope.Scope> = fake.loading,
) => Marimo.make(loading).pipe(Effect.provide(Layer.merge(widgets, SecureRandom.layerWebCrypto)));

const mountIn = (
  renderer: OutputRenderer.Interface,
  media: OutputRenderer.Media,
  page: Document = document,
) =>
  Effect.gen(function* () {
    const scope = yield* Scope.make();
    const element = page.createElement("div");
    const mount = yield* renderer.mount(element, media).pipe(Scope.provide(scope));
    const container = element.firstElementChild;
    return { element, container, mount, release: Scope.close(scope, Exit.void) };
  });

const frameStyles = () => document.head.querySelectorAll("style[title='marimo-studio-frame']");

describe("Marimo.make", () => {
  it.effect("loads the bundle on the first mount and only then", () =>
    Effect.gen(function* () {
      const fake = yield* fakeBundle;
      const renderer = yield* adapter(fake);
      expect(fake.loads()).toBe(0);
      yield* mountIn(renderer, html("<p>a</p>"));
      yield* mountIn(renderer, html("<p>b</p>"));
      expect(fake.loads()).toBe(1);
    }),
  );

  it.effect("renders into a shadow root on a child of the element", () =>
    Effect.gen(function* () {
      const renderer = yield* adapter(yield* fakeBundle);
      const { element, container } = yield* mountIn(renderer, html("<p id='a'>a</p>"));

      expect(element.children).toHaveLength(1);
      expect(container?.shadowRoot?.querySelector("#a")?.textContent).toBe("a");
    }),
  );

  it.effect("replaces changed media in place and leaves equal media alone", () =>
    Effect.gen(function* () {
      const fake = yield* fakeBundle;
      yield* Effect.scoped(
        Effect.gen(function* () {
          const renderer = yield* adapter(fake);
          const { element, container, mount } = yield* mountIn(renderer, html("<p>a</p>"));
          yield* mount.replace(html("<p>a</p>"));
          yield* mount.replace(html("<p>b</p>"));

          expect(element.firstElementChild).toBe(container);
        }),
      );

      expect(fake.log).toStrictEqual([
        "connect",
        "render <p>a</p>",
        "update <p>b</p>",
        "disconnect",
      ]);
    }),
  );

  it.effect("releasing a mount unmounts its view and empties the element", () =>
    Effect.gen(function* () {
      const fake = yield* fakeBundle;
      const renderer = yield* adapter(fake);
      const { element, release } = yield* mountIn(renderer, html("<p>a</p>"));
      yield* release;

      expect(element.childNodes).toHaveLength(0);
      expect(fake.log.at(-1)).toBe("unmount");
    }),
  );

  it.effect(
    "closing the adapter's scope disconnects the bundle and removes its document style",
    () =>
      Effect.gen(function* () {
        const fake = yield* fakeBundle;
        yield* Effect.scoped(
          Effect.gen(function* () {
            yield* mountIn(yield* adapter(fake), html("<p>a</p>"));
            expect(frameStyles()).toHaveLength(1);
          }),
        );

        expect(frameStyles()).toHaveLength(0);
        expect(fake.log.at(-1)).toBe("disconnect");
      }),
  );

  it.effect("a mount that leaves while the bundle loads leaves nothing behind for the next", () =>
    Effect.gen(function* () {
      const fake = yield* fakeBundle;
      const live = { sheets: 0 };
      const acquired = yield* Deferred.make<void>();
      const loaded = yield* Deferred.make<void>();
      // The renderer's stylesheet joins the document before its bundle loads.
      const loading = Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            live.sheets += 1;
          }),
          () =>
            Effect.sync(() => {
              live.sheets -= 1;
            }),
        );
        yield* Deferred.succeed(acquired, undefined);
        yield* Deferred.await(loaded);
        return yield* fake.loading;
      });
      const renderer = yield* adapter(fake, Widgets.unavailable, loading);

      const first = yield* Effect.forkChild(mountIn(renderer, html("<p>a</p>")));
      yield* Deferred.await(acquired);
      yield* Fiber.interrupt(first);
      const second = yield* Effect.forkChild(mountIn(renderer, html("<p>b</p>")));
      yield* Deferred.succeed(loaded, undefined);
      yield* Fiber.join(second);

      expect(live.sheets).toBe(1);
      expect(frameStyles()).toHaveLength(1);
      expect(fake.log.filter((entry) => entry === "connect")).toHaveLength(1);
    }),
  );

  it.effect("without a channel, controls show as disabled and their sends reject", () =>
    Effect.gen(function* () {
      const fake = yield* fakeBundle;
      const { container } = yield* mountIn(yield* adapter(fake), html(SLIDER));
      // The adapter marks controls from a MutationObserver callback.
      yield* Effect.promise(() => Promise.resolve());
      const control = container?.shadowRoot?.querySelector("marimo-ui-element");

      expect(container?.hasAttribute(Marimo.CONTROLS_UNAVAILABLE_ATTRIBUTE)).toBe(true);
      expect(control?.getAttribute("aria-disabled")).toBe("true");
      expect(reached(control)).toStrictEqual(["Tab"]);
      const sent = yield* Effect.promise(() =>
        fake
          .client()
          .send({ kind: "set_values", values: { "Xref-0": 55 } }, "key-1")
          .then(
            () => "resolved",
            (cause: unknown) => cause,
          ),
      );
      expect(sent).toMatchObject({
        _tag: "WidgetsError",
        reason: "unavailable",
        message: "Controls are not available on this page.",
      });
    }),
  );

  it.effect("with a channel limited to some controls, only the others show as disabled", () =>
    Effect.gen(function* () {
      const widgets = Layer.succeed(
        Widgets.Service,
        Widgets.Service.of({
          set: () => Effect.void,
          refresh: Effect.void,
          send: () => Effect.void,
          messages: Stream.make(
            Widgets.Event.Access({ writes: { controls: new Set(["Xref-0"]) } }),
          ),
        }),
      );
      const other = SLIDER.replace("Xref-0", "Other-0");
      const renderer = yield* adapter(yield* fakeBundle, widgets);
      const { container } = yield* mountIn(renderer, html(SLIDER + other));
      yield* Effect.promise(() => Promise.resolve());
      const disabled = [
        ...(container?.shadowRoot?.querySelectorAll("marimo-ui-element") ?? []),
      ].map((control) => control.getAttribute("aria-disabled"));

      expect(container?.hasAttribute(Marimo.CONTROLS_UNAVAILABLE_ATTRIBUTE)).toBe(false);
      expect(disabled).toStrictEqual([null, "true"]);
    }),
  );

  it.effect("keeps links and text outside controls available in read-only output", () =>
    Effect.gen(function* () {
      const renderer = yield* adapter(yield* fakeBundle);
      const { container } = yield* mountIn(
        renderer,
        html(
          '<marimo-ui-element object-id="wrapper-0"><marimo-lazy></marimo-lazy></marimo-ui-element>',
        ),
      );
      const plugin = container?.shadowRoot?.querySelector("marimo-lazy");
      const nested = plugin?.attachShadow({ mode: "open" });
      if (nested === undefined) {
        throw new Error("Expected a plugin shadow root.");
      }
      nested.innerHTML = '<p>Selectable text <a href="/details">Details</a></p>' + SLIDER;
      yield* Effect.promise(() => Promise.resolve());

      expect(nested.querySelector("a")?.getAttribute("href")).toBe("/details");
      expect(reached(plugin?.parentElement)).toHaveLength(4);
      expect(reached(nested.querySelector("marimo-ui-element"))).toStrictEqual(["Tab"]);
    }),
  );

  it.effect("with a channel, sends reach Widgets with their key", () =>
    Effect.gen(function* () {
      const sends: Array<[Widgets.Request, string]> = [];
      const widgets = Layer.succeed(
        Widgets.Service,
        Widgets.Service.of({
          set: () => Effect.void,
          refresh: Effect.void,
          send: (request, key) => Effect.sync(() => void sends.push([request, key])),
          messages: Stream.make(Widgets.Event.Access({ writes: { controls: null } })),
        }),
      );
      const fake = yield* fakeBundle;
      const { container } = yield* mountIn(yield* adapter(fake, widgets), html(SLIDER));
      yield* Effect.promise(() =>
        fake.client().send({ kind: "set_values", values: { "Xref-0": 55 } }, "key-1"),
      );

      expect(container?.hasAttribute(Marimo.CONTROLS_UNAVAILABLE_ATTRIBUTE)).toBe(false);
      expect(sends).toStrictEqual([[{ kind: "set_values", values: { "Xref-0": 55 } }, "key-1"]]);
    }),
  );

  it.effect("closing the adapter's scope interrupts a send in flight", () =>
    Effect.gen(function* () {
      const started = yield* Deferred.make<void>();
      const widgets = Layer.succeed(
        Widgets.Service,
        Widgets.Service.of({
          set: () => Effect.void,
          refresh: Effect.void,
          send: () => Effect.andThen(Deferred.succeed(started, undefined), Effect.never),
          messages: Stream.make(Widgets.Event.Access({ writes: { controls: null } })),
        }),
      );
      const fake = yield* fakeBundle;
      const sent = yield* Effect.scoped(
        Effect.gen(function* () {
          yield* mountIn(yield* adapter(fake, widgets), html(SLIDER));
          const sent = yield* Effect.forkChild(
            Effect.promise(() =>
              fake
                .client()
                .send({ kind: "set_values", values: { "Xref-0": 55 } }, "key-1")
                .then(
                  () => "resolved",
                  () => "rejected",
                ),
            ),
          );
          yield* Deferred.await(started);
          return sent;
        }),
      );

      expect(yield* Fiber.join(sent)).toBe("rejected");
    }),
  );
});

const decodeState = Schema.decodeUnknownSync(Overlay.WidgetState);

const uiValue = (id: string, value: number) => ({
  op: "send-ui-element-message",
  ui_element: id,
  message: { type: "marimo-ui-value-update", value },
});

const counter = (state: Record<string, Schema.Json>) => ({
  op: "model-lifecycle",
  model_id: "m-1",
  message: { method: "open", state, buffer_paths: [], buffers: [] },
});

const synced = (slider: number, models: ReadonlyArray<unknown> = [], runtime = "rt-1") =>
  Widgets.Event.Synced({
    state: decodeState({ runtime_id: runtime, values: { "Xref-0": slider }, models }),
  });

const runtimeMessage = (message: Schema.Json, requestId: string | null = null, runtime = "rt-1") =>
  Widgets.Event.Message({
    runtimeId: decodeState({ runtime_id: runtime, values: {}, models: [] }).runtime_id,
    requestId,
    message,
  });

/**
 * A slider mounted over live `Widgets` whose events a test offers. A send
 * succeeds, or fails while `failing` is set.
 */
const live = Effect.gen(function* () {
  const fake = yield* fakeBundle;
  const events = yield* Queue.unbounded<Widgets.Event>();
  const state = { failing: false, refreshes: 0 };
  const widgets = Layer.succeed(
    Widgets.Service,
    Widgets.Service.of({
      set: () => Effect.void,
      refresh: Effect.sync(() => {
        state.refreshes += 1;
      }),
      send: () =>
        state.failing
          ? Effect.fail(Widgets.WidgetsError.make({ reason: "unavailable", message: "Lost." }))
          : Effect.void,
      messages: Stream.make(Widgets.Event.Access({ writes: { controls: null } })).pipe(
        Stream.concat(Stream.fromQueue(events)),
      ),
    }),
  );
  const renderer = yield* adapter(fake, widgets);
  const mounted = yield* mountIn(renderer, html(SLIDER));
  return {
    fake,
    renderer,
    mounted,
    offer: (...offered: ReadonlyArray<Widgets.Event>) =>
      Effect.asVoid(Queue.offerAll(events, offered)),
    applied: (count: number) =>
      Effect.forEach(Array.from({ length: count }), () => Queue.take(fake.applied), {
        concurrency: 1,
      }),
    send: (request: Widgets.Request, key: string, previous?: Bundle.ControlValues) =>
      Effect.promise(() =>
        fake
          .client()
          .send(request, key, previous)
          .then(
            () => "sent",
            () => "failed",
          ),
      ),
    failing: (failing: boolean) => {
      state.failing = failing;
    },
    refreshes: () => state.refreshes,
  };
});

const MODEL = Schema.decodeSync(Overlay.ModelId)("m-1");

const setSlider = (value: number) => ({ kind: "set_values", values: { "Xref-0": value } }) as const;

describe("Marimo.make with live widgets", () => {
  it.effect("applies the widget state to marimo's registries", () =>
    Effect.gen(function* () {
      const { offer, applied } = yield* live;
      yield* offer(synced(55, [counter({ count: 3 })]));

      expect(yield* applied(2)).toStrictEqual([uiValue("Xref-0", 55), counter({ count: 3 })]);
    }),
  );

  it.effect("reads the state again for a mounted widget whose model it lacks", () =>
    Effect.gen(function* () {
      const { mounted, offer, applied, refreshes } = yield* live;
      const widget = (model: string) =>
        html(`<marimo-ui-element object-id='Xref-1'><marimo-anywidget
          data-model-id='"${model}"'></marimo-anywidget></marimo-ui-element>`);
      yield* offer(synced(55, [counter({ count: 3 })]));
      yield* applied(2);
      yield* mounted.mount.replace(widget("m-1"));
      yield* Effect.promise(() => Promise.resolve());
      expect(refreshes()).toBe(0);

      // Its cell ran again, which opened another model.
      yield* mounted.mount.replace(widget("m-2"));
      yield* Effect.promise(() => Promise.resolve());
      expect(refreshes()).toBe(1);

      const element = mounted.container?.shadowRoot?.querySelector("marimo-anywidget");
      element?.setAttribute("data-model-id", '"m-3"');
      yield* Effect.promise(() => Promise.resolve());
      expect(refreshes()).toBe(2);
    }),
  );

  it.effect("reads the state again once a widget holds another the page lacks", () =>
    Effect.gen(function* () {
      const { offer, applied, refreshes } = yield* live;
      const holds = (child: string) =>
        runtimeMessage({
          op: "model-lifecycle",
          model_id: "m-1",
          message: { method: "update", state: { child }, buffer_paths: [], buffers: [] },
        });
      yield* offer(synced(55, [counter({ count: 3 })]));
      yield* applied(2);
      yield* offer(holds("anywidget:m-1"));
      yield* applied(1);
      expect(refreshes()).toBe(0);

      yield* offer(holds("anywidget:m-2"));
      yield* applied(1);
      yield* Effect.yieldNow;
      expect(refreshes()).toBe(1);
    }),
  );

  it.effect("keeps a sent value shown until a read reports it", () =>
    Effect.gen(function* () {
      const { offer, applied, send } = yield* live;
      yield* offer(synced(55));
      yield* applied(1);
      expect(yield* send(setSlider(56), "key-1")).toBe("sent");
      yield* offer(synced(55), synced(56), synced(57));

      expect(yield* applied(1)).toStrictEqual([uiValue("Xref-0", 57)]);
    }),
  );

  it.effect("shows a value the runtime sends over a pending edit", () =>
    Effect.gen(function* () {
      const { offer, applied, send } = yield* live;
      yield* offer(synced(55));
      yield* applied(1);
      yield* send(setSlider(56), "key-1");
      yield* offer(runtimeMessage(uiValue("Xref-0", 60)));

      expect(yield* applied(1)).toStrictEqual([uiValue("Xref-0", 60)]);
    }),
  );

  it.effect("keeps a newer edit shown when the runtime reports an older one", () =>
    Effect.gen(function* () {
      const { offer, applied, send } = yield* live;
      yield* offer(synced(55));
      yield* applied(1);
      yield* send(setSlider(56), "key-1");
      yield* send(setSlider(57), "key-2");
      yield* offer(runtimeMessage(uiValue("Xref-0", 56)), runtimeMessage(uiValue("Xref-1", 9)));

      expect(yield* applied(1)).toStrictEqual([uiValue("Xref-1", 9)]);
    }),
  );

  it.effect("shows the read's value once a pending edit's wait ends", () =>
    Effect.gen(function* () {
      const { offer, applied, send } = yield* live;
      yield* offer(synced(55));
      yield* applied(1);
      yield* send(setSlider(56), "key-1");
      yield* offer(synced(54));
      yield* TestClock.adjust(Marimo.CONFIRM_WAIT);

      expect(yield* applied(1)).toStrictEqual([uiValue("Xref-0", 54)]);
    }),
  );

  it.effect("restores the runtime's value when a send fails", () =>
    Effect.gen(function* () {
      const { offer, applied, send, failing } = yield* live;
      yield* offer(synced(55));
      yield* applied(1);
      failing(true);

      expect(yield* send(setSlider(56), "key-1")).toBe("failed");
      expect(yield* applied(1)).toStrictEqual([uiValue("Xref-0", 55)]);
    }),
  );

  it.effect("a rejected first edit restores the control value present before the edit", () =>
    Effect.gen(function* () {
      const { applied, send, failing } = yield* live;
      failing(true);

      expect(yield* send(setSlider(56), "first", { "Xref-0": 10 })).toBe("failed");
      expect(yield* applied(1)).toStrictEqual([uiValue("Xref-0", 10)]);
    }),
  );

  it.effect("holds back only the model members an edit changed", () =>
    Effect.gen(function* () {
      const { offer, applied, send } = yield* live;
      yield* offer(synced(55, [counter({ count: 3, label: "a" })]));
      yield* applied(2);
      yield* send(
        {
          kind: "model",
          model_id: MODEL,
          message: { kind: "update", state: { count: 4 }, buffer_paths: [] },
          buffers: [],
        },
        "key-1",
      );
      yield* offer(synced(55, [counter({ count: 3, label: "b" })]));

      expect(yield* applied(1)).toStrictEqual([
        {
          op: "model-lifecycle",
          model_id: "m-1",
          message: { method: "update", state: { label: "b" }, buffer_paths: [], buffers: [] },
        },
      ]);
    }),
  );

  it.effect("settles a function call with the result that carries its key", () =>
    Effect.gen(function* () {
      const { fake, offer, applied } = yield* live;
      const result = { op: "function-call-result", function_call_id: "call-1", found: true };
      yield* offer(runtimeMessage(result, "call-1"));

      expect(yield* applied(1)).toStrictEqual([result]);
      expect(fake.log).toContain("resolve call-1");
    }),
  );

  it.effect("hydrates the replacement runtime and ignores messages from the previous one", () =>
    Effect.gen(function* () {
      const { fake, offer, applied } = yield* live;
      yield* offer(synced(55));
      yield* applied(1);
      yield* offer(
        synced(3, [], "rt-2"),
        runtimeMessage(uiValue("Xref-0", 55)),
        runtimeMessage({ op: "function-call-result" }, "old-call"),
        runtimeMessage(uiValue("Xref-0", 4), null, "rt-2"),
      );

      expect(yield* applied(2)).toStrictEqual([uiValue("Xref-0", 3), uiValue("Xref-0", 4)]);
      expect(fake.log.slice(-4)).toStrictEqual(["clear", "apply", "refresh", "apply"]);
    }),
  );

  it.effect("restores confirmed values and updates mounted controls as write access changes", () =>
    Effect.gen(function* () {
      const { mounted, offer, applied, send, fake } = yield* live;
      const control = mounted.container?.shadowRoot?.querySelector("marimo-ui-element");
      yield* offer(synced(55));
      yield* applied(1);
      expect(yield* send(setSlider(56), "first")).toBe("sent");
      expect(control?.getAttribute("aria-disabled")).toBeNull();
      expect(reached(control)).toStrictEqual(["ArrowRight", "Tab", "mousedown", "click"]);

      yield* offer(Widgets.Event.Access({ writes: null }));
      expect(yield* applied(1)).toStrictEqual([uiValue("Xref-0", 55)]);
      expect(fake.log).toContain("reject calls");
      expect(control?.getAttribute("aria-disabled")).toBe("true");
      expect(reached(control)).toStrictEqual(["Tab"]);
      expect(yield* send(setSlider(57), "blocked")).toBe("failed");

      yield* offer(Widgets.Event.Access({ writes: { controls: new Set(["Xref-0"]) } }), synced(58));
      yield* applied(1);
      expect(control?.getAttribute("aria-disabled")).toBeNull();
      expect(reached(control)).toStrictEqual(["ArrowRight", "Tab", "mousedown", "click"]);
      expect(yield* send(setSlider(59), "restored")).toBe("sent");
    }),
  );

  it.effect("disables a control's plugin and its widget parts while writes are unavailable", () =>
    Effect.gen(function* () {
      const { mounted, offer, applied } = yield* live;
      const plugin = mounted.container?.shadowRoot?.querySelector("marimo-slider");
      const thumb = document.createElement("span");
      thumb.setAttribute("role", "slider");
      plugin?.attachShadow({ mode: "open" }).append(thumb);

      yield* offer(Widgets.Event.Access({ writes: null }), synced(55));
      yield* applied(1);
      expect(plugin?.getAttribute("data-disabled")).toBe("true");
      expect(thumb.getAttribute("aria-disabled")).toBe("true");

      yield* offer(Widgets.Event.Access({ writes: { controls: null } }), synced(56));
      yield* applied(1);
      expect(plugin?.hasAttribute("data-disabled")).toBe(false);
      expect(thumb.hasAttribute("aria-disabled")).toBe(false);
    }),
  );

  it.effect("disables a control's widget parts in the document of a frame", () =>
    Effect.gen(function* () {
      const frame = yield* Effect.acquireRelease(
        Effect.sync(() => {
          const frame = document.createElement("iframe");
          document.body.append(frame);
          return frame;
        }),
        (frame) => Effect.sync(() => frame.remove()),
      );
      const page = frame.contentDocument;
      if (page === null) {
        throw new Error("Expected a connected frame.");
      }
      const { offer, applied, renderer } = yield* live;
      const { container } = yield* mountIn(renderer, html(SLIDER), page);
      const thumb = page.createElement("span");
      thumb.setAttribute("role", "slider");
      const plugin = container?.shadowRoot?.querySelector("marimo-slider");
      plugin?.attachShadow({ mode: "open" }).append(thumb);
      yield* offer(Widgets.Event.Access({ writes: null }), synced(55));
      yield* applied(1);

      expect(plugin?.getAttribute("data-disabled")).toBe("true");
      expect(thumb.getAttribute("aria-disabled")).toBe("true");
    }),
  );

  it.effect("keeps a control the notebook disabled disabled when writes return", () =>
    Effect.gen(function* () {
      const { mounted, offer, applied } = yield* live;
      const plugin = mounted.container?.shadowRoot?.querySelector("marimo-slider");
      plugin?.setAttribute("data-disabled", "true");

      yield* offer(Widgets.Event.Access({ writes: null }), synced(55));
      yield* applied(1);
      yield* offer(Widgets.Event.Access({ writes: { controls: null } }), synced(56));
      yield* applied(1);

      expect(plugin?.getAttribute("data-disabled")).toBe("true");
    }),
  );

  it.effect("keeps the last output on reset and refreshes it after the new widget read", () =>
    Effect.gen(function* () {
      const { fake, offer, applied, send } = yield* live;
      yield* offer(synced(55, [counter({ count: 3 })]));
      yield* applied(2);
      expect(yield* send(setSlider(56), "first")).toBe("sent");

      yield* offer(Widgets.Event.Reset(), Widgets.Event.Access({ writes: null }));
      expect(yield* applied(1)).toStrictEqual([uiValue("Xref-0", 55)]);
      yield* TestClock.adjust(Marimo.CONFIRM_WAIT);
      expect(fake.log).not.toContain("clear");
      expect(fake.log).not.toContain("refresh");

      yield* offer(Widgets.Event.Access({ writes: { controls: null } }));
      expect(yield* send(setSlider(57), "while-waiting-for-read")).toBe("failed");
      yield* offer(synced(54, [counter({ count: 4 })]));
      expect(yield* applied(2)).toStrictEqual([uiValue("Xref-0", 54), counter({ count: 4 })]);
      yield* offer(runtimeMessage(uiValue("Xref-1", 9)));
      yield* applied(1);
      expect(fake.log.slice(-5)).toStrictEqual(["clear", "apply", "apply", "refresh", "apply"]);
      expect(yield* send(setSlider(59), "after-read")).toBe("sent");
    }),
  );
});

describe("Marimo.make sends", () => {
  it.effect("draws a new key for each send that names none, and keeps a key the bundle names", () =>
    Effect.gen(function* () {
      const fake = yield* fakeBundle;
      const keys: Array<string> = [];
      const widgets = Layer.succeed(
        Widgets.Service,
        Widgets.Service.of({
          set: () => Effect.void,
          refresh: Effect.void,
          send: (_request, key) =>
            Effect.sync(() => {
              keys.push(key);
            }),
          messages: Stream.make(Widgets.Event.Access({ writes: { controls: null } })),
        }),
      );
      yield* mountIn(yield* adapter(fake, widgets), html(SLIDER));
      yield* Effect.promise(() => fake.client().send(setSlider(56)));
      yield* Effect.promise(() => fake.client().send(setSlider(57)));
      yield* Effect.promise(() => fake.client().send(setSlider(58), "call-1"));

      expect(keys).toHaveLength(3);
      expect(keys[0]).not.toBe(keys[1]);
      expect(keys[2]).toBe("call-1");
    }),
  );
});
