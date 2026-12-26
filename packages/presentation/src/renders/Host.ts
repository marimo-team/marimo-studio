/**
 * `<marimo-output render="main.typ">`: an element that shows the files a view
 * provider renders from notebook results.
 *
 * The element follows its render's `Render` record through
 * `Lifecycle.transition`. It keeps the last files on screen while new ones
 * render and shows a failed render's diagnostics beside them. The main file
 * shows by its media type, with a Download link, the toolbar, and the
 * problems list in the element's shadow root, and boxes over PDF pages, images,
 * and videos in its light DOM mark the parts of the files that notebook
 * results produced. Markup inside the element replaces the stock presentation,
 * and the page fills it from `element.marimoRender`. On a page that runs its
 * notebook in the browser, every render element reports
 * `render-results-unavailable`: Studio renders from the results of a notebook
 * it runs, and this page's results stay in the page.
 *
 * @module
 */
import * as Reference from "@marimo-studio/protocol/Reference";
import * as Render from "@marimo-studio/protocol/Render";
import { Schema } from "effect";

import type { RenderRecord } from "../api.ts";
import type { Readiness } from "../Readiness.ts";
import type { Records } from "./Records.ts";
import type { ReadProducer } from "./regions.ts";

import { dispatchHost } from "../Readiness.ts";
import * as Lifecycle from "./Lifecycle.ts";
import { markupSurfaces, RenderRegions } from "./regions.ts";
import { RenderView } from "./view.ts";

const isSource = Schema.is(Render.RenderSource);

/**
 * The cell that produced `read`, a target of the render or a narrower
 * selector of a value or output target, such as `rows[2]` for `rows`.
 */
const producerOf =
  (bundle: Render.RenderBundle) =>
  (read: string): ReadProducer | undefined => {
    let found: Render.RenderRead | undefined;
    for (const item of bundle.reads) {
      const narrows =
        read === item.target ||
        (item.kind !== "cell" &&
          (read.startsWith(`${item.target}.`) || read.startsWith(`${item.target}[`)));
      if (narrows && item.target.length > (found?.target.length ?? -1)) {
        found = item;
      }
    }
    if (found === undefined || found.cell_id === null) {
      return undefined;
    }
    const producer: ReadProducer = {
      cellId: found.cell_id,
      selector: found.kind === "cell" ? null : read,
    };
    const { source } = Reference.parse(found.target);
    return found.cell_name === null
      ? producer
      : { ...producer, label: Reference.format({ source, target: found.cell_name }) };
  };

/** One render element's presentation and lifecycle, while its element is connected. */
export class RenderHost {
  readonly #host: HTMLElement;
  readonly #records: Records | null;
  readonly #readiness: Readiness;
  #state: Lifecycle.State;
  #view: RenderView | null = null;
  #regions: RenderRegions | null = null;
  #release: Array<() => void> = [];
  /** Stops the presentation of the bundle on its way. */
  #showing: AbortController | null = null;

  constructor(host: HTMLElement, source: string, records: Records | null, readiness: Readiness) {
    this.#host = host;
    this.#records = records;
    this.#readiness = readiness;
    this.#state = Lifecycle.initial(source);
  }

  /** The files the element shows, as `element.marimoRender` holds them. */
  get current(): RenderRecord | undefined {
    return this.#state.shown?.record;
  }

  connect(): void {
    const root = this.#host.shadowRoot ?? this.#host.attachShadow({ mode: "open" });
    const view = new RenderView(root, () => this.#showRegions());
    this.#view = view;
    this.#regions = new RenderRegions(this.#host, view.regionAnchor());
    const { source } = this.#state;
    if (!isSource(source)) {
      return this.#apply(Lifecycle.Message.Failed({ diagnostics: [Lifecycle.invalid(source)] }));
    }
    if (this.#records === null) {
      return this.#apply(
        Lifecycle.Message.Failed({ diagnostics: [Lifecycle.resultsUnavailable(source)] }),
      );
    }
    const records = this.#records;
    this.#write();
    const resized = () => view.resize();
    let stopResize = () => globalThis.removeEventListener("resize", resized);
    if ("ResizeObserver" in globalThis) {
      const observer = new ResizeObserver(resized);
      observer.observe(view.observedElement());
      stopResize = () => observer.disconnect();
    } else {
      globalThis.addEventListener("resize", resized);
    }
    // A page that presents the files itself points its images and videos at
    // them after each update, and the regions follow.
    const markup = new MutationObserver((records) => {
      if (records.some((record) => !this.#regions?.owns(record))) {
        this.#showRegions();
      }
    });
    markup.observe(this.#host, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["src", "poster", "data-marimo-render-file", "data-marimo-render-page"],
    });
    this.#release = [
      stopResize,
      () => markup.disconnect(),
      records.subscribe((snapshot) => this.#apply(Lifecycle.Message.Records({ snapshot }))),
    ];
  }

  disconnect(): void {
    for (const release of this.#release.splice(0)) {
      release();
    }
    this.#showing?.abort();
    this.#showing = null;
    this.#regions?.clear();
    this.#view?.destroy();
    this.#view = null;
    this.#regions = null;
    this.#state = Lifecycle.initial(this.#state.source);
    this.#readiness.forget(this.#host);
  }

  #apply(message: Lifecycle.Message): void {
    const { state, effects } = Lifecycle.transition(this.#state, message);
    this.#state = state;
    this.#write();
    for (const effect of effects) {
      this.#perform(effect);
    }
  }

  #perform(effect: Lifecycle.Effect): void {
    switch (effect._tag) {
      case "Present":
        return this.#present(effect.shown);
      case "Abort":
        this.#showing?.abort();
        this.#showing = null;
        return;
      case "Regions":
        return this.#showRegions();
      case "Dispatch":
        return dispatchHost(this.#host, effect.type, effect.detail);
    }
  }

  /** Present `shown` off screen, and report once it shows or fails to. */
  #present(shown: Lifecycle.Shown): void {
    const view = this.#view;
    if (view === null) {
      return;
    }
    this.#showing?.abort();
    const controller = new AbortController();
    this.#showing = controller;
    void view.show(shown.record, controller.signal).then(
      () => {
        if (!controller.signal.aborted) {
          this.#apply(Lifecycle.Message.Presented({ shown }));
        }
      },
      (cause: unknown) => {
        if (!controller.signal.aborted) {
          this.#apply(
            Lifecycle.Message.Unpresentable({
              bundle: shown.bundle.id,
              message:
                cause instanceof Error ? cause.message : "The rendered file could not be shown.",
            }),
          );
        }
      },
    );
  }

  /** Show what the state says: the problems, the status line, and the phase. */
  #write(): void {
    const state = this.#state;
    this.#view?.showProblems(Lifecycle.problems(state));
    this.#view?.setStatus(Lifecycle.status(state));
    const failure = Lifecycle.failure(state);
    if (failure === null) {
      delete this.#host.dataset.marimoDiagnosticMessage;
      delete this.#host.dataset.marimoDiagnosticHint;
    } else {
      this.#host.dataset.marimoDiagnosticMessage = failure.message;
      this.#host.dataset.marimoDiagnosticHint = failure.hint;
    }
    this.#readiness.report(this.#host, {
      phase: Lifecycle.phase(state),
      failure: failure === null ? null : { ...failure, hint: failure.hint || undefined },
      scope: "output",
      target: state.source,
    });
  }

  /** Show the shown bundle's regions over the surfaces that present it. */
  #showRegions(): void {
    const shown = this.#state.shown;
    const regions = this.#regions;
    const view = this.#view;
    if (regions === null || view === null) {
      return;
    }
    if (shown === null) {
      regions.clear();
      return;
    }
    const stock = view.surfaces();
    regions.show(
      shown.record,
      stock.length > 0 ? stock : markupSurfaces(this.#host, shown.record),
      shown.bundle.reads.map((read) => read.target),
      producerOf(shown.bundle),
    );
  }
}
