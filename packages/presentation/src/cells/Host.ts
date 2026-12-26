/**
 * `<marimo-cell name="...">`: a host that shows one notebook cell's result.
 *
 * The element follows the page's notebook connection while it is in the
 * document. Its behavior is `Lifecycle.transition`: the element observes its
 * target, folds the observation into its state, and performs the effects
 * the transition returns. It renders into its own light DOM:
 *
 * ```html
 * <marimo-cell name="summary" data-state="ready">
 *   <div data-marimo-cell-output>…</div>
 *   <div data-marimo-cell-console>…</div>
 *   <div data-marimo-cell-error role="alert">…</div>
 * </marimo-cell>
 * ```
 *
 * @module
 */
import type * as S from "@marimo-team/host-protocol/Schemas";

import * as Notebook from "@marimo-studio/notebook/Notebook";
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import { Effect, Exit, Queue, Scope } from "effect";
import { AtomRegistry } from "effect/reactivity";

import type { Problem } from "../problems.ts";
import type { Readiness } from "../Readiness.ts";
import type { Resolve } from "../Sources.ts";
import type { Claims } from "./Claims.ts";

import { dispatchHost } from "../Readiness.ts";
import * as Lifecycle from "./Lifecycle.ts";

export interface Dependencies {
  readonly resolve: Resolve;
  readonly readiness: Readiness;
}

type Media = typeof S.Media.Type;

/** The parts of a host's light DOM, each mounted for the life of one work scope. */
const makeParts = Effect.fnUntraced(function* (host: HTMLElement) {
  const renderer = yield* OutputRenderer.Service;
  const owner = yield* Effect.scope;
  const output = document.createElement("div");
  output.setAttribute("data-marimo-cell-output", "");
  const logs = document.createElement("div");
  logs.setAttribute("data-marimo-cell-console", "");
  const error = document.createElement("div");
  error.setAttribute("data-marimo-cell-error", "");
  error.setAttribute("role", "alert");
  let outputMount: {
    readonly scope: Scope.Closeable;
    readonly mount: OutputRenderer.Mount;
  } | null = null;
  let consoleScope: Scope.Closeable | null = null;
  let errorScope: Scope.Closeable | null = null;

  const close = (scope: Scope.Closeable | null) =>
    scope === null ? Effect.void : Scope.close(scope, Exit.void);
  const mountInto = (scope: Scope.Closeable, element: HTMLElement, media: Media) =>
    renderer.mount(element, media).pipe(Scope.provide(scope));

  const showOutput = Effect.fnUntraced(function* (media: Media | null) {
    if (media === null) {
      yield* close(outputMount?.scope ?? null);
      outputMount = null;
    } else if (outputMount !== null) {
      yield* outputMount.mount.replace(media);
    } else {
      const scope = yield* Scope.fork(owner);
      outputMount = { scope, mount: yield* mountInto(scope, output, media) };
    }
  });

  const showConsole = Effect.fnUntraced(function* (entries: ReadonlyArray<typeof S.Console.Type>) {
    yield* close(consoleScope);
    consoleScope = null;
    logs.replaceChildren();
    if (entries.length === 0) {
      return;
    }
    const scope = yield* Scope.fork(owner);
    consoleScope = scope;
    let text: HTMLPreElement | null = null;
    for (const entry of entries) {
      if (entry.content.kind === "text") {
        if (text === null) {
          text = document.createElement("pre");
          logs.append(text);
        }
        const span = document.createElement("span");
        span.dataset.stream = entry.content.stream;
        span.textContent = entry.content.text;
        text.append(span);
      } else {
        text = null;
        const media = document.createElement("div");
        logs.append(media);
        yield* mountInto(scope, media, entry.content.media);
      }
    }
  });

  const showFailure = Effect.fnUntraced(function* (failure: Lifecycle.Failure | null) {
    yield* close(errorScope);
    errorScope = null;
    error.replaceChildren();
    if (failure === null) {
      return;
    }
    const message = document.createElement("p");
    message.textContent = failure.message;
    error.append(message);
    if (failure.traceback !== null) {
      const traceback = document.createElement("div");
      error.append(traceback);
      errorScope = yield* Scope.fork(owner);
      yield* mountInto(errorScope, traceback, failure.traceback);
    }
  });

  // Insert each part where it belongs without moving parts already in place,
  // so mounted output keeps its DOM.
  const arrange = (parts: ReadonlyArray<HTMLElement>) => {
    parts.forEach((part, index) => {
      const current = host.children[index] ?? null;
      if (current !== part) {
        host.insertBefore(part, current);
      }
    });
    for (const extra of [...host.children].slice(parts.length)) {
      extra.remove();
    }
  };

  // Remove only these parts: the host may already show the parts of the
  // next work scope when an element returns to the document at once.
  const clear = Effect.gen(function* () {
    yield* Effect.all([close(outputMount?.scope ?? null), close(consoleScope), close(errorScope)], {
      concurrency: 1,
    });
    outputMount = null;
    consoleScope = null;
    errorScope = null;
    for (const part of [output, logs, error]) {
      part.remove();
    }
  });

  yield* Effect.addFinalizer(() => clear);

  return {
    render: (shown: Lifecycle.Shown) =>
      Effect.gen(function* () {
        if (outputMount === null && consoleScope === null && errorScope === null) {
          host.replaceChildren();
        }
        // A native renderer needs a connected iframe before it can mount.
        arrange([
          ...(shown.media === null ? [] : [output]),
          ...(shown.console.length === 0 ? [] : [logs]),
          ...(shown.failure === null ? [] : [error]),
        ]);
        yield* showOutput(shown.media);
        yield* showConsole(shown.console);
        yield* showFailure(shown.failure);
      }),
    clear,
  };
});

type Parts = Effect.Success<ReturnType<typeof makeParts>>;

/**
 * Observe `name` in the notebook's state, and when another host releases it,
 * until interrupted. Each observation goes to `apply` in order.
 */
const follow = Effect.fnUntraced(function* (options: {
  readonly host: HTMLElement;
  readonly name: string | null;
  readonly claims: Claims;
  readonly apply: (observation: Lifecycle.Observation, parts: Parts) => Effect.Effect<void>;
}) {
  const { host, name, claims } = options;
  // The runtime can be built already and run this synchronously. Yield so
  // that no event fires before the code that inserted the host returns.
  yield* Effect.yieldNow;
  const notebook = yield* Notebook.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const parts = yield* makeParts(host);
  const observations = yield* Queue.unbounded<Lifecycle.Observation>();
  const observe = () =>
    Queue.offerUnsafe(
      observations,
      Lifecycle.observe({
        result: registry.get(notebook.state),
        name,
        owner: name !== null && claims.owns(name, host),
      }),
    );
  yield* Effect.acquireRelease(
    Effect.sync(() => registry.subscribe(notebook.state, observe, { immediate: true })),
    (stop) => Effect.sync(stop),
  );
  yield* Effect.acquireRelease(
    Effect.sync(() => claims.subscribe(observe)),
    (stop) => Effect.sync(stop),
  );
  while (true) {
    yield* options.apply(yield* Queue.take(observations), parts);
  }
}, Effect.scoped);

/** The `<marimo-cell>` element class over `dependencies`. */
export function define(dependencies: Dependencies): CustomElementConstructor {
  const { resolve, readiness } = dependencies;

  return class MarimoCellElement extends HTMLElement {
    static observedAttributes = ["name"];

    #state: Lifecycle.HostState = Lifecycle.initial;
    #release: (() => void) | null = null;
    #connected = false;
    #source: string | null = null;

    connectedCallback(): void {
      this.#connected = true;
      this.#start();
    }

    disconnectedCallback(): void {
      this.#connected = false;
      this.#stop();
      Effect.runSync(this.#apply(Lifecycle.Message.Released(), null));
      readiness.forget(this);
    }

    attributeChangedCallback(
      _attribute: string,
      previous: string | null,
      next: string | null,
    ): void {
      if (previous === next || !this.#connected) {
        return;
      }
      this.#stop();
      Effect.runSync(this.#apply(Lifecycle.Message.Retargeted(), null));
      this.#start();
    }

    #start(): void {
      const reference = this.getAttribute("name");
      const resolved = resolve(reference ?? "");
      if ("failure" in resolved) {
        this.#source = null;
        this.#unavailable(resolved.failure);
        return;
      }
      const { connection, cellClaims: claims, name: source } = resolved.source;
      this.#source = source;
      const name = reference === null ? null : resolved.target;
      const lease = connection.hold();
      const unclaim = name === null || name === "" ? () => {} : claims.claim(name, this);
      this.#release = () => {
        unclaim();
        lease.release();
      };
      this.#write();
      lease.run(
        follow({
          host: this,
          name,
          claims,
          apply: (observation, parts) =>
            this.#apply(Lifecycle.Message.Observed({ observation }), parts),
        }),
        (problem) => this.#unavailable(problem),
      );
    }

    #unavailable(problem: Problem): void {
      Effect.runSync(
        this.#apply(
          Lifecycle.Message.Observed({
            observation: Lifecycle.Observation.Unavailable({
              failure: { ...problem, traceback: null },
            }),
          }),
          null,
        ),
      );
    }

    #stop(): void {
      this.#release?.();
      this.#release = null;
    }

    /**
     * Fold `message` into the host's state and perform its effects. Without
     * `parts`, which belong to a running work scope, renders empty the host.
     */
    #apply(message: Lifecycle.Message, parts: Parts | null): Effect.Effect<void> {
      const { state, effects } = Lifecycle.transition(this.#state, message);
      this.#state = state;
      const rendered = Effect.forEach(
        effects,
        (effect) => {
          if (effect._tag === "Dispatch") {
            return Effect.void;
          }
          if (parts === null) {
            return Effect.sync(() => {
              if (effect._tag !== "Render" || effect.shown.failure === null) {
                this.replaceChildren();
                return;
              }
              const error = this.ownerDocument.createElement("div");
              error.setAttribute("data-marimo-cell-error", "");
              error.setAttribute("role", "alert");
              const message = this.ownerDocument.createElement("p");
              message.textContent = effect.shown.failure.message;
              error.append(message);
              this.replaceChildren(error);
            });
          }
          return effect._tag === "Render" ? parts.render(effect.shown) : parts.clear;
        },
        { concurrency: 1, discard: true },
      );
      return Effect.andThen(
        rendered,
        Effect.sync(() => {
          this.#write();
          for (const effect of effects) {
            if (effect._tag !== "Dispatch") {
              continue;
            }
            dispatchHost(this, effect.type, { name: this.getAttribute("name"), ...effect.detail });
          }
        }),
      );
    }

    /** Write the state's attributes and report it to the page's readiness. */
    #write(): void {
      const name = this.getAttribute("name");
      readiness.report(this, {
        phase: Lifecycle.phase(this.#state),
        failure: this.#state._tag === "Failed" ? this.#state.failure : null,
        freshness: Lifecycle.freshness(this.#state),
        scope: "cell",
        source: this.#source,
        target: name ?? undefined,
        lens: { source: Lifecycle.source(this.#state), label: name ?? "" },
      });
    }
  };
}
