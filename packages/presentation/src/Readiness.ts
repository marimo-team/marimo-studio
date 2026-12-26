/**
 * Presentation readiness: one state for the page's notebook connection and
 * every mounted element, written to `<html data-marimo-studio-state>`.
 *
 * The page is `connecting` until a notebook's first `ready`, `loading` while
 * an element waits for a result, or while one of several notebooks connects or a
 * connection just dropped, `reconnecting` while a connection stays down,
 * `ready` once every element shows its result, an error, or a missing target,
 * and `error` when every connection is lost or failed for good.
 * `marimo-studio:runtime-ready` fires on the document each time the
 * connection becomes live, and `marimo-studio:idle` each time the page
 * becomes `ready`. The diagnostics of the connections go to the page's
 * notice.
 *
 * @module
 */
import type { Freshness } from "@marimo-studio/notebook/Freshness";
import type * as Entry from "@marimo-studio/protocol/Entry";

import type { Source } from "./Lens.ts";
import type { Problem } from "./problems.ts";

import * as Lens from "./Lens.ts";

/** An element's lifecycle phase, as its `data-state` reports it. */
export type Phase = "connecting" | "loading" | "updating" | "ready" | "missing" | "error";

export type PageState = "connecting" | "loading" | "reconnecting" | "ready" | "error";

/**
 * A notebook connection's state: `interrupted` just after the stream went
 * down, `reconnecting` once that lasts, and `failed` once the connection is
 * lost or failed for good.
 */
export type ConnectionState =
  | "closed"
  | "connecting"
  | "live"
  | "interrupted"
  | "reconnecting"
  | "failed";

/** Report a state of the notebook connection that `Readiness.connect` started. */
export type Report = (state: ConnectionState, diagnostic?: Diagnostic | null) => void;

/** One problem the page carries, as `marimoStudio.diagnostics()` lists it. */
export interface Diagnostic extends Entry.PageDiagnostic {
  readonly code: string;
  readonly message: string;
  readonly hint?: string | undefined;
  readonly severity: "error" | "warning";
  /**
   * `runtime` for the notebook connection, `page` for an error the page's
   * own scripts raised, or the kind of the element it concerns.
   */
  readonly scope: "runtime" | "page" | "cell" | "output" | "value";
  /** The notebook whose connection failed, on a page that names it. */
  readonly source?: string | undefined;
  /** The cell or value the element shows, as the page names it. */
  readonly target?: string | undefined;
  /** Where a page script raised the error: the script's URL, line, and column. */
  readonly location?: Location | undefined;
}

export interface Location {
  readonly url: string;
  readonly line: number;
  readonly column: number;
}

/** What an element shows, as `Readiness.report` writes it. */
export interface HostReport {
  readonly phase: Phase;
  /** Why the element shows an error, while its phase is `error`. */
  readonly failure: Problem | null;
  /** Whether the result the element shows is outdated, or null without one to compare. */
  readonly freshness?: Freshness | null | undefined;
  readonly scope: "cell" | "output" | "value";
  /** The notebook the element reads, or undefined for a render, which reads any mix. */
  readonly source?: string | null | undefined;
  /** The element's cell name, value selector, or render source. */
  readonly target?: string | undefined;
  /**
   * False in the `missing` phase of a notebook that has not run a cell. Every
   * element misses its result then, so none counts as a problem.
   */
  readonly ran?: boolean | undefined;
  /** The notebook source of what the element shows, and the label Lens names it by. */
  readonly lens?: { readonly source: Source | null; readonly label: string } | undefined;
}

// A cell keeps its previous result on screen while it runs again, so an
// updating cell is not busy.
const BUSY: Readonly<Record<HostReport["scope"], ReadonlySet<Phase>>> = {
  cell: new Set(["connecting", "loading"]),
  output: new Set(["connecting", "loading", "updating"]),
  value: new Set(["connecting", "loading", "updating"]),
};

/** Dispatch an element event that bubbles and crosses shadow boundaries. */
export function dispatchHost<Detail extends object>(
  host: Element,
  type: string,
  detail: Detail,
): void {
  host.dispatchEvent(new CustomEvent(type, { bubbles: true, composed: true, detail }));
}

/** Set the attribute `name` of `host`, or remove it without a `value`. */
const write = (host: Element, name: string, value: string | undefined): void => {
  if (value === undefined) {
    host.removeAttribute(name);
  } else {
    host.setAttribute(name, value);
  }
};

const DIAGNOSTIC_LIMIT = 200;
const PAGE_ERROR_LIMIT = 20;

/** What an exported page says while its controls select no recorded state. */
const UNRECORDED: Diagnostic = {
  code: "state-unrecorded",
  message: "This combination of settings was not recorded. The results show the last recorded one.",
  severity: "warning",
  scope: "runtime",
};

/** What an element in the `missing` phase tells the author, by its kind. */
const missing = (scope: HostReport["scope"], target: string | undefined): Diagnostic => ({
  code: `${scope}-missing`,
  message:
    scope === "cell"
      ? `No output for “${target ?? ""}”.`
      : `No notebook value for “${target ?? ""}”.`,
  hint:
    scope === "cell"
      ? "Check the cell name and run the cell in marimo."
      : "Check the variable name and run its cell in marimo.",
  severity: "warning",
  scope,
  target,
});

interface ConnectionReport {
  state: ConnectionState;
  diagnostic: Diagnostic | null;
}

export function pageState(
  connections: Iterable<ConnectionState>,
  phases: Iterable<Phase>,
): PageState {
  const states = new Set(connections);
  states.delete("closed");
  const [only] = states;
  if (states.size === 1 && (only === "failed" || only === "connecting")) {
    return only === "failed" ? "error" : "connecting";
  }
  if (states.has("reconnecting")) {
    return "reconnecting";
  }
  if (states.has("connecting") || states.has("interrupted")) {
    return "loading";
  }
  for (const phase of phases) {
    if (phase === "connecting" || phase === "loading" || phase === "updating") {
      return "loading";
    }
  }
  return "ready";
}

/** Show a reader the diagnostics that concern the page's results, or none. */
export type Notice = (diagnostics: ReadonlyArray<Diagnostic>) => void;

export class Readiness {
  readonly #root: HTMLElement;
  readonly #notice: Notice;
  #noticed = "[]";
  readonly #hosts = new Map<
    Element,
    {
      readonly source: string | null | undefined;
      readonly phase: Phase;
      readonly diagnostic: Diagnostic | null;
    }
  >();
  readonly #connections = new Map<string | null, ConnectionReport>();
  readonly #waiters: Array<() => void> = [];
  readonly #entering = new Map<string | null, Array<{ resolve: () => void; waiting: boolean }>>();
  readonly #pageErrors: Array<Diagnostic> = [];
  #unrecorded = false;
  readonly #listeners = new Set<(diagnostics: ReadonlyArray<Diagnostic>) => void>();
  #reported = "[]";
  // Pages mount their elements after the runtime module runs, so the page stays
  // `connecting` until an element or the connection first reports.
  #started = false;
  #state: PageState | undefined;
  #scheduled = false;

  constructor(root: HTMLElement, notice: Notice = () => {}) {
    this.#root = root;
    this.#notice = notice;
    this.#schedule();
  }

  get state(): PageState | undefined {
    return this.#state;
  }

  /**
   * Follow a notebook source's connection. Opening another connection for
   * the same source replaces the previous reporter.
   */
  connect(source: string | null = null): Report {
    const report: ConnectionReport = { state: "connecting", diagnostic: null };
    this.#connections.set(source, report);
    this.#started = true;
    this.#schedule();
    return (state, diagnostic = null) => {
      if (this.#connections.get(source) !== report) {
        return;
      }
      const previous = report.state;
      report.state = state;
      report.diagnostic =
        diagnostic === null || source === null ? diagnostic : { ...diagnostic, source };
      if (state === "closed") {
        this.#connections.delete(source);
      }
      this.#schedule();
      if (state === "live" && previous !== "live") {
        this.#root.ownerDocument.dispatchEvent(
          new CustomEvent(
            "marimo-studio:runtime-ready",
            source === null ? undefined : { detail: { source } },
          ),
        );
      }
    };
  }

  /**
   * Write an element's phase to its `data-state` and `aria-busy`, its result's
   * freshness to `data-freshness` and `data-freshness-reason`, its failure's
   * code to `data-marimo-diagnostic-code`, `data-marimo-studio-unrun` while
   * its notebook has not run, and the Lens attributes of what it shows, and count the phase and failure toward the page's state.
   */
  report(host: Element, report: HostReport): void {
    const { phase, failure, freshness, scope, target, lens, source, ran = true } = report;
    host.setAttribute("data-state", phase);
    if (BUSY[scope].has(phase)) {
      host.setAttribute("aria-busy", "true");
    } else {
      host.removeAttribute("aria-busy");
    }
    write(host, "data-freshness", freshness?.kind);
    write(
      host,
      "data-freshness-reason",
      freshness?.kind === "outdated" ? freshness.reason : undefined,
    );
    write(host, "data-marimo-diagnostic-code", failure?.code);
    host.toggleAttribute("data-marimo-studio-unrun", phase === "missing" && !ran);
    if (lens !== undefined) {
      Lens.mark(host, lens.source, lens.label);
    }
    let diagnostic: Diagnostic | null = null;
    if (failure !== null) {
      diagnostic = {
        code: failure.code,
        message: failure.message,
        hint: failure.hint,
        severity: "error",
        scope,
        target,
      };
    } else if (phase === "missing" && ran) {
      diagnostic = missing(scope, target);
    }
    this.#started = true;
    this.#hosts.set(host, { source, phase, diagnostic });
    this.#schedule();
  }

  /**
   * Count an error a page script raised. The page keeps the latest
   * `PAGE_ERROR_LIMIT` distinct errors.
   */
  pageError(diagnostic: Diagnostic): void {
    const same = (other: Diagnostic) =>
      other.message === diagnostic.message &&
      other.location?.url === diagnostic.location?.url &&
      other.location?.line === diagnostic.location?.line &&
      other.location?.column === diagnostic.location?.column;
    if (this.#pageErrors.some(same)) {
      return;
    }
    this.#pageErrors.push(diagnostic);
    this.#pageErrors.splice(0, this.#pageErrors.length - PAGE_ERROR_LIMIT);
    this.#schedule();
  }

  /** Say whether an exported page's controls select no recorded state. */
  unrecorded(unrecorded: boolean): void {
    if (this.#unrecorded !== unrecorded) {
      this.#unrecorded = unrecorded;
      this.#schedule();
    }
  }

  /**
   * Call `listener` with the page's diagnostics now and each time they
   * change, until the returned function stops it.
   */
  follow(listener: (diagnostics: ReadonlyArray<Diagnostic>) => void): () => void {
    this.#listeners.add(listener);
    listener(this.diagnostics());
    return () => this.#listeners.delete(listener);
  }

  forget(host: Element): void {
    if (this.#hosts.delete(host)) {
      this.#schedule();
    }
  }

  /**
   * Wait for what the page shows of one notebook to settle after its next
   * update. Renders count while every notebook answers, since one may read
   * another that does not.
   */
  entered(source: string | null = null): Promise<void> {
    return new Promise((resolve) => {
      const waiters = this.#entering.get(source) ?? [];
      waiters.push({ resolve, waiting: false });
      this.#entering.set(source, waiters);
      this.#schedule();
    });
  }

  /** Resolve once the page is `ready`. */
  ready(): Promise<void> {
    if (this.#state === "ready" && !this.#scheduled) {
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      this.#waiters.push(resolve);
    });
  }

  diagnostics(): ReadonlyArray<Diagnostic> {
    const all = [
      ...this.#connectionDiagnostics(),
      ...(this.#unrecorded ? [UNRECORDED] : []),
      ...this.#pageErrors,
      ...[...this.#hosts.values()].flatMap(({ diagnostic }) =>
        diagnostic === null ? [] : [diagnostic],
      ),
    ];
    return all.slice(0, DIAGNOSTIC_LIMIT);
  }

  #connectionDiagnostics(): ReadonlyArray<Diagnostic> {
    return [...this.#connections.values()].flatMap(({ diagnostic }) =>
      diagnostic === null ? [] : [diagnostic],
    );
  }

  #schedule(): void {
    if (this.#scheduled) {
      return;
    }
    this.#scheduled = true;
    queueMicrotask(() => {
      this.#scheduled = false;
      this.#evaluate();
    });
  }

  #evaluate(): void {
    if (this.#listeners.size > 0) {
      const diagnostics = this.diagnostics();
      const reported = JSON.stringify(diagnostics);
      if (reported !== this.#reported) {
        this.#reported = reported;
        for (const listener of this.#listeners) {
          listener(diagnostics);
        }
      }
    }
    const connections = Array.from(this.#connections.values(), ({ state }) => state);
    const hosts = Array.from(this.#hosts.values());
    const answering = connections.every((state) => state === "live");
    for (const [source, waiters] of this.#started ? this.#entering : []) {
      const connection = this.#connections.get(source)?.state ?? "closed";
      const state = pageState(
        [connection],
        hosts
          .filter((host) => host.source === source || (host.source === undefined && answering))
          .map(({ phase }) => phase),
      );
      const remaining = waiters.filter((waiter) => {
        if (
          state === "error" ||
          (state === "ready" && (waiter.waiting || connection === "closed"))
        ) {
          waiter.resolve();
          return false;
        }
        waiter.waiting ||= state !== "ready";
        return true;
      });
      if (remaining.length === 0) {
        this.#entering.delete(source);
      } else {
        this.#entering.set(source, remaining);
      }
    }
    const next = this.#started
      ? pageState(
          connections,
          hosts.map(({ phase }) => phase),
        )
      : "connecting";
    const entered = next !== this.#state;
    if (entered) {
      this.#state = next;
      this.#root.setAttribute("data-marimo-studio-state", next);
    }
    const noticed = [...this.#connectionDiagnostics(), ...(this.#unrecorded ? [UNRECORDED] : [])];
    const key = JSON.stringify(noticed);
    if (key !== this.#noticed) {
      this.#noticed = key;
      this.#notice(noticed);
    }
    if (next !== "ready") {
      return;
    }
    // `ready()` waits whenever an evaluation is due, so a page that stays
    // ready answers its waiters too.
    if (entered) {
      // The whole page settled, so no notebook's update is still due.
      for (const { resolve } of [...this.#entering.values()].flat()) {
        resolve();
      }
      this.#entering.clear();
      this.#root.ownerDocument.dispatchEvent(new CustomEvent("marimo-studio:idle"));
    }
    for (const resolve of this.#waiters.splice(0)) {
      resolve();
    }
  }
}
