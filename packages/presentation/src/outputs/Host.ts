/**
 * `<marimo-output value="...">`: an element that renders one notebook value, a
 * value the view's `view.toml` declares or a selector, through the page's
 * output renderer. It reads the value by its host name for its media types.
 *
 * Without `accept` the element renders the value as marimo displays it. With
 * `accept`, such as `accept="image/svg+xml image/png"`, it renders the first
 * listed image type the value has. The element reads `accept` once, when it
 * first connects. A page mounts each output target once: a second element for
 * it shows `duplicate-output-element`, or `output-accept-conflict` when it lists
 * other media types. `<marimo-output render="main.typ">` is a render element,
 * which `renders/Host.ts` runs, and `element.marimoRender` holds its files. A
 * value element renders into its own light DOM:
 *
 * ```html
 * <marimo-output value="chart" data-state="ready">
 *   <div data-marimo-output-content>…</div>
 *   <p data-marimo-output-error role="alert">…</p>
 * </marimo-output>
 * ```
 *
 * @module
 */
import * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import {
  DISPLAY_ACCEPT,
  hostName,
  IMAGE_TYPES,
  MAX_ACCEPTED,
} from "@marimo-studio/protocol/experimental/ValueNames";
import { Effect, Exit, Scope } from "effect";

import type { RenderErrorDetail, RenderRecord } from "../api.ts";
import type { Problem } from "../problems.ts";
import type { Readiness } from "../Readiness.ts";
import type { RenderHost } from "../renders/Host.ts";
import type { Records } from "../renders/Records.ts";
import type { Resolve } from "../Sources.ts";
import type { Visible } from "../values/Driver.ts";
import type { Target } from "../values/Target.ts";

import { dispatchHost } from "../Readiness.ts";
import { OUTPUT_LIMIT } from "../values/Decode.ts";
import { follow, visible } from "../values/Driver.ts";
import * as Lifecycle from "../values/Lifecycle.ts";
import * as Reads from "../values/Reads.ts";
import { rootOf } from "../values/Target.ts";

export type Media = OutputRenderer.Media;

export interface Dependencies {
  readonly resolve: Resolve;
  readonly readiness: Readiness;
  /**
   * The records of the view's renders, for render hosts. Null on a page that
   * runs its notebook itself, whose results Studio never renders from.
   */
  readonly renders: Records | null;
}

type Accept =
  | { readonly ok: true; readonly types: ReadonlyArray<string> }
  | { readonly ok: false; readonly failure: Problem };

/** The media types an `accept` attribute lists, or why the element cannot use it. */
function parseAccept(text: string | null, dynamic: boolean): Accept {
  if (text === null) {
    return { ok: true, types: DISPLAY_ACCEPT };
  }
  const invalid = (message: string): Accept => ({
    ok: false,
    failure: {
      code: "projection-accept-invalid",
      message,
      hint: 'List image types, such as accept="image/svg+xml image/png".',
    },
  });
  if (dynamic) {
    return invalid(
      "An element with data-marimo-allow shows each target as the elements that name it do.",
    );
  }
  const types = [
    ...new Set(
      text
        .split(/[\s,]+/)
        .filter((item) => item !== "")
        .map((item) => item.toLowerCase()),
    ),
  ];
  const other = types.find((type) => !IMAGE_TYPES.includes(type));
  if (other !== undefined) {
    return invalid(`A page shows ${IMAGE_TYPES.join(", ")}, not ${other}.`);
  }
  if (types.length > MAX_ACCEPTED) {
    return invalid(`The accept attribute lists more than ${MAX_ACCEPTED} media types.`);
  }
  return { ok: true, types: types.length === 0 ? DISPLAY_ACCEPT : types };
}

const fail = (code: string, message: string, hint?: string): Target => ({
  kind: "unavailable",
  failure: hint === undefined ? { code, message } : { code, message, hint },
});

/** The content part of an element, mounted for the life of one work scope. */
const makeContent = Effect.fnUntraced(function* (host: HTMLElement) {
  const renderer = yield* OutputRenderer.Service;
  const owner = yield* Effect.scope;
  const content = document.createElement("div");
  content.setAttribute("data-marimo-output-content", "");
  let mounted: { readonly scope: Scope.Closeable; readonly mount: OutputRenderer.Mount } | null =
    null;
  const clear = Effect.gen(function* () {
    if (mounted !== null) {
      yield* Scope.close(mounted.scope, Exit.void);
    }
    mounted = null;
    content.remove();
  });
  yield* Effect.addFinalizer(() => clear);
  return {
    show: (media: Media) =>
      Effect.gen(function* () {
        if (content.parentNode !== host) {
          host.prepend(content);
        }
        if (mounted !== null) {
          return yield* mounted.mount.replace(media);
        }
        const scope = yield* Scope.fork(owner);
        mounted = {
          scope,
          mount: yield* renderer.mount(content, media).pipe(Scope.provide(scope)),
        };
      }),
    clear,
  };
});

type Content = Effect.Success<ReturnType<typeof makeContent>>;

const boundCell = (state: Lifecycle.State) =>
  state.target.kind === "bound" ? state.target.cellId : null;

/** The accept list of each output element, as it first read it. */
const accepted = new WeakMap<Element, Accept>();

const sameTypes = (a: Accept | undefined, b: Accept | undefined) =>
  a?.ok === true && b?.ok === true && a.types.join(",") === b.types.join(",");

/** The `<marimo-output>` element class over `dependencies`. */
export function define(dependencies: Dependencies): CustomElementConstructor {
  const { resolve, readiness, renders } = dependencies;

  return class MarimoOutputElement extends HTMLElement {
    static observedAttributes = ["value", "render"];

    #state: Lifecycle.State = Lifecycle.initial;
    #release: (() => void) | null = null;
    #render: RenderHost | null = null;
    #error: HTMLElement | null = null;
    #source: string | null = null;
    /** Whether the element is connected, past its `connectedCallback`. */
    #connected = false;
    /** Whether the element is a value element, rather than a render element. */
    #active = false;

    connectedCallback(): void {
      this.#connected = true;
      this.#start();
    }

    disconnectedCallback(): void {
      this.#connected = false;
      this.#stop();
      if (this.#active) {
        this.#apply(Lifecycle.Message.Released());
      }
      this.#active = false;
      readiness.forget(this);
    }

    attributeChangedCallback(_name: string, previous: string | null, next: string | null): void {
      // Upgrading a parsed element reports its attributes before it connects.
      if (previous === next || !this.#connected) {
        return;
      }
      this.#stop();
      if (this.#active) {
        this.#apply(Lifecycle.Message.Retargeted());
      }
      this.#start();
    }

    /** The files a render element shows, once its first render is ready. */
    get marimoRender(): RenderRecord | undefined {
      return this.#render?.current;
    }

    get #selector(): string {
      return this.getAttribute("value") ?? "";
    }

    #start(): void {
      const value = this.getAttribute("value");
      const render = this.getAttribute("render");
      if (render !== null) {
        if (value === null) {
          this.#active = false;
          this.#startRender(render);
          return;
        }
        this.#active = true;
        return this.#observe(
          fail(
            "render-element-invalid",
            "One <marimo-output> shows a render or a value, not both.",
            'Show a render with render="main.typ", or a value with value="chart".',
          ),
        );
      }
      this.#active = true;
      const resolved = resolve(this.#selector);
      if ("failure" in resolved) {
        this.#source = null;
        return this.#observe({ kind: "unavailable", failure: resolved.failure });
      }
      const { target } = resolved;
      const { connection, outputClaims: claims, declared, name: source } = resolved.source;
      this.#source = source;
      let accept = accepted.get(this);
      if (accept === undefined) {
        accept = parseAccept(this.getAttribute("accept"), this.hasAttribute("data-marimo-allow"));
        accepted.set(this, accept);
      }
      if (!accept.ok) {
        return this.#observe({ kind: "unavailable", failure: accept.failure });
      }
      const variable = rootOf(declared, target);
      if (variable.kind === "invalid") {
        return this.#observe(fail(variable.code, variable.message));
      }
      const lease = connection.hold();
      const unclaim = claims.claim(target, this);
      this.#release = () => {
        unclaim();
        lease.release();
      };
      const own = accept;
      const name = hostName(target, own.types);
      lease.run(
        Effect.gen({ self: this }, function* () {
          const reads = yield* Reads.Service;
          const content = yield* makeContent(this);
          return yield* follow<Media>({
            root: variable.root,
            subscribe: (listener) => claims.subscribe(listener),
            override: (observed) => {
              const owner = claims.owner(target);
              if (owner === this) {
                return observed;
              }
              return sameTypes(own, owner === undefined ? undefined : accepted.get(owner))
                ? fail(
                    "duplicate-output-element",
                    `Another <marimo-output> on this page already shows ${this.#selector}.`,
                    "Show each output in one element.",
                  )
                : fail(
                    "output-accept-conflict",
                    `Another <marimo-output> shows ${this.#selector} as other media types.`,
                    "List the same media types on every element of an output.",
                  );
            },
            fold: (message) => this.#fold(message),
            read: (key) => reads.output({ key, name, accept: own.types, limit: OUTPUT_LIMIT }),
            perform: (effects) => this.#perform(effects, content),
          });
        }).pipe(Effect.scoped),
        (failure) => this.#observe({ kind: "unavailable", failure }),
      );
      this.#write();
    }

    /**
     * Run a render element, whose module loads on first use: pages without
     * renders never load it.
     */
    #startRender(source: string): void {
      let stopped = false;
      this.#release = () => {
        stopped = true;
      };
      readiness.report(this, {
        phase: "connecting",
        failure: null,
        scope: "output",
        target: source,
      });
      void import("../renders/Host.ts").then(
        ({ RenderHost }) => {
          if (stopped) {
            return;
          }
          this.#render = new RenderHost(this, source, renders, readiness);
          this.#render.connect();
        },
        (cause: unknown) => {
          if (!stopped) {
            this.#unloaded(source, cause);
          }
        },
      );
    }

    /** Report that the render element's module failed to load, as after a redeploy. */
    #unloaded(source: string, cause: unknown): void {
      const failure = {
        code: "render-element-unavailable",
        message: `The page could not load its viewer for rendered files: ${cause instanceof Error ? cause.message : String(cause)}`,
        hint: "Reload the page.",
      };
      readiness.report(this, { phase: "error", failure, scope: "output", target: source });
      const detail: RenderErrorDetail = {
        render: source,
        ...failure,
        diagnostics: [{ ...failure, severity: "error", source: null }],
      };
      dispatchHost(this, "marimo-output-error", detail);
    }

    #stop(): void {
      this.#render?.disconnect();
      this.#render = null;
      this.#release?.();
      this.#release = null;
    }

    #fold(message: Lifecycle.Message<Media>): ReadonlyArray<Lifecycle.Effect<Media>> {
      const { state, effects } = Lifecycle.transition(this.#state, message);
      this.#state = state;
      return effects;
    }

    /** Apply an observation made outside a running lifecycle. */
    #observe(target: Target): void {
      this.#apply(Lifecycle.Message.Observed({ target }));
    }

    /** Fold a message that arrives outside a running lifecycle, whose reads have stopped. */
    #apply(message: Lifecycle.Message<Media>): void {
      Effect.runSync(this.#perform(visible(this.#fold(message)), null));
    }

    /**
     * Perform a step's effects and write the state. Without `content`, which
     * belongs to a running lifecycle, the host has nothing mounted and a
     * clear empties it.
     */
    #perform(effects: ReadonlyArray<Visible<Media>>, content: Content | null): Effect.Effect<void> {
      return Effect.andThen(
        Effect.forEach(effects, (effect) => this.#show(effect, content), {
          concurrency: 1,
          discard: true,
        }),
        Effect.sync(() => this.#write()),
      );
    }

    #show(effect: Visible<Media>, content: Content | null): Effect.Effect<void> {
      switch (effect._tag) {
        case "Show":
          return content === null ? Effect.void : content.show(effect.payload);
        case "Clear":
          return content === null ? Effect.sync(() => this.replaceChildren()) : content.clear;
        case "Ready":
          return Effect.sync(() => {
            if (!effect.first && !effect.entering && !effect.changed) {
              return;
            }
            dispatchHost(
              this,
              effect.first ? "marimo-output-ready" : "marimo-output-updated",
              this.#detail(effect.shown.cellId, { mimetype: effect.shown.mimetype ?? undefined }),
            );
          });
        case "Failed":
          return Effect.sync(() =>
            dispatchHost(
              this,
              "marimo-output-error",
              this.#detail(boundCell(this.#state), {
                code: effect.failure.code,
                message: effect.failure.message,
                hint: effect.failure.hint,
              }),
            ),
          );
      }
    }

    #detail(cellId: string | null, fields: Record<string, string | undefined>) {
      return { selector: this.#selector, cellId: cellId ?? undefined, ...fields };
    }

    /** Write the state's attributes and error, and report it to the page's readiness. */
    #write(): void {
      const state = this.#state;
      const phase = Lifecycle.phase(state);
      const failure = phase === "error" ? (state.failed?.failure ?? null) : null;
      if (failure === null) {
        this.#error?.remove();
      } else {
        this.#error ??= document.createElement("p");
        this.#error.setAttribute("data-marimo-output-error", "");
        this.#error.setAttribute("role", "alert");
        this.#error.textContent = failure.message;
        if (this.#error.parentNode !== this) {
          this.append(this.#error);
        }
      }
      readiness.report(this, {
        phase,
        failure,
        freshness: Lifecycle.freshness(state),
        scope: "output",
        source: this.#source,
        target: this.#selector,
        ran: Lifecycle.ran(state),
        lens: { source: Lifecycle.source(state, this.#selector), label: this.#selector },
      });
    }
  };
}
