/**
 * The page's Lens dock: the notebook's
 * [Lens](https://github.com/marimo-team/marimo-lens), mounted beside the
 * page's content while the page may drive the notebook's widgets, so
 * selections made on the page reach the same Lens as selections made in the
 * notebook.
 *
 * `follow` finds the Lens in the widget stream the page already follows. A
 * page receives a Lens that none of its cells shows only from `open` and from
 * marimo's editor. The dock mounts with the page's `OutputRenderer` into an
 * element of its own at the end of `parent`, outside `#app-shell`. Lens draws
 * its dock fixed in the viewport, and the element is fixed with no height, so
 * the page keeps its layout.
 *
 * @module
 */
import * as Notebook from "@marimo-studio/notebook/Notebook";
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import * as Widgets from "@marimo-studio/notebook/Widgets";
import * as Operations from "@marimo-studio/protocol/Operations";
import { Effect, Exit, Scope, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import * as Lifecycle from "./Lifecycle.ts";

/** Marks the element that holds the dock. */
export const DOCK_ATTRIBUTE = "data-marimo-studio-lens-dock";

/** The markup marimo's renderer mounts the widget model `id` for. */
const display = (id: string): OutputRenderer.Media => {
  const json = JSON.stringify(id).replaceAll("&", "&amp;").replaceAll('"', "&quot;");
  return {
    mimetype: "text/html",
    data: `<marimo-anywidget data-initial-value="{}" data-model-id="${json}"></marimo-anywidget>`,
  };
};

/** Run the Lens dock of the connection's notebook in `parent`, until interrupted. */
export const follow = Effect.fnUntraced(function* (parent: HTMLElement) {
  const notebook = yield* Notebook.Service;
  const widgets = yield* Widgets.Service;
  const renderer = yield* OutputRenderer.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const owner = yield* Effect.scope;
  let state = Lifecycle.initial;
  let mounted: { readonly id: string; readonly scope: Scope.Closeable } | null = null;

  const show = Effect.fnUntraced(function* (id: string | null) {
    if (id === (mounted?.id ?? null)) {
      return;
    }
    if (mounted !== null) {
      yield* Scope.close(mounted.scope, Exit.void);
      mounted = null;
    }
    if (id === null) {
      return;
    }
    const element = document.createElement("div");
    element.setAttribute(DOCK_ATTRIBUTE, "");
    element.style.setProperty("position", "fixed");
    element.style.setProperty("inset", "auto 0 0 0");
    element.style.setProperty("height", "0");
    const scope = yield* Scope.fork(owner);
    mounted = { id, scope };
    yield* Scope.addFinalizer(
      scope,
      Effect.sync(() => element.remove()),
    );
    parent.append(element);
    yield* renderer.mount(element, display(id)).pipe(Scope.provide(scope));
  });

  const runtimes = AtomRegistry.toStream(registry, notebook.state).pipe(
    Stream.filter(AsyncResult.isSuccess),
    Stream.map(({ value }) =>
      value.runtime?.state.status === "ready" &&
      value.notebook?.operations.includes(Operations.WidgetSend) === true
        ? value.runtime.id
        : null,
    ),
    Stream.changes,
    Stream.map((runtimeId) => Lifecycle.Message.Runtime({ runtimeId })),
  );
  const events = widgets.messages.pipe(Stream.map((event) => Lifecycle.Message.Widgets({ event })));
  yield* Stream.merge(runtimes, events).pipe(
    Stream.runForEach((message) => {
      state = Lifecycle.transition(state, message);
      return show(Lifecycle.docked(state));
    }),
  );
}, Effect.scoped);
