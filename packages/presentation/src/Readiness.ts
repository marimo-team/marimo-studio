/**
 * Presentation readiness: one state for the page's notebook connection and
 * every mounted host, written to `<html data-marimo-studio-state>`.
 *
 * The page is `connecting` until the notebook's first `ready`, `loading`
 * while a host waits for a result or the connection just dropped,
 * `reconnecting` while the connection stays down, `ready` once every host
 * shows its result, an error, or a missing target, and `error` when the
 * connection is lost or failed for good. `marimo-studio:runtime-ready` fires
 * on the document each time the connection becomes live, and
 * `marimo-studio:idle` each time the page becomes `ready`. The diagnostics
 * with scope `runtime`, those of the connections and of an export whose
 * controls select no recorded state, go to the page's notice.
 *
 * @module
 */
import type * as Entry from "@marimo-studio/protocol/Entry";

import type { Source } from "./Lens.ts";
import type { Problem } from "./problems.ts";

import * as Lens from "./Lens.ts";

/** A host's lifecycle phase, as its `data-state` reports it. */
export type Phase = "connecting" | "loading" | "stale" | "ready" | "missing" | "error";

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
   * own scripts raised, or the kind of the host it concerns.
   */
  readonly scope: "runtime" | "page" | "cell" | "output" | "value";
  /** The name the page gives the notebook source. */
  readonly source?: string | undefined;
  /** The host's cell name or value selector. */
  readonly target?: string | undefined;
  /** Where a page script raised the error: the script's URL, line, and column. */
  readonly location?: Location | undefined;
}

export interface Location {
  readonly url: string;
  readonly line: number;
  readonly column: number;
}

/** What a host shows, as `Readiness.report` writes it. */
export interface HostReport {
  readonly phase: Phase;
  /** Why the host shows an error, while its phase is `error`. */
  readonly failure: Problem | null;
  readonly scope: "cell" | "output" | "value";
  readonly source?: string | null | undefined;
  /** The host's cell name, value selector, or render source. */
  readonly target?: string | undefined;
  /** The notebook source of what the host shows, and the label Lens names it by. */
  readonly lens?: { readonly source: Source | null; readonly label: string } | undefined;
}

// A cell keeps its previous result on screen while it runs again, so a stale
// cell is not busy.
const BUSY: Readonly<Record<HostReport["scope"], ReadonlySet<Phase>>> = {
  cell: new Set(["connecting", "loading"]),
  output: new Set(["connecting", "loading", "stale"]),
  value: new Set(["connecting", "loading", "stale"]),
};

/** Dispatch a host event that bubbles and crosses shadow boundaries. */
export function dispatchHost<Detail extends object>(
  host: Element,
  type: string,
  detail: Detail,
): void {
  host.dispatchEvent(new CustomEvent(type, { bubbles: true, composed: true, detail }));
}

const DIAGNOSTIC_LIMIT = 200;
const PAGE_ERROR_LIMIT = 20;

/** The notice of an exported page whose controls select no recorded state. */
const UNRECORDED: Diagnostic = {
  code: "state-unrecorded",
  message: "This combination of settings was not recorded. The results show the last recorded one.",
  severity: "warning",
  scope: "runtime",
};

/** What a host in the `missing` phase tells the author, by its kind. */
const missing = (scope: HostReport["scope"], target: string | undefined): Diagnostic => ({
  code: `${scope}-missing`,
  message:
    scope === "cell"
      ? `No output for “${target ?? ""}”.`
      : `No notebook value for “${target ?? ""}”.`,
  hint:
    scope === "cell"
      ? "Check the cell name and run the cell in marimo."
      : "Check the variable name and run the cell that defines it.",
  severity: "warning",
  scope,
  target,
});

interface ConnectionReport {
  state: ConnectionState;
  diagnostic: Diagnostic | null;
}

const connectionOrder: ReadonlyArray<ConnectionState> = [
  "failed",
  "reconnecting",
  "connecting",
  "interrupted",
];

export function pageState(connection: ConnectionState, phases: Iterable<Phase>): PageState {
  if (connection === "failed") {
    return "error";
  }
  if (connection === "reconnecting" || connection === "connecting") {
    return connection;
  }
  if (connection === "interrupted") {
    return "loading";
  }
  for (const phase of phases) {
    if (phase === "connecting" || phase === "loading" || phase === "stale") {
      return "loading";
    }
  }
  return "ready";
}

/** Show the diagnostics of the page's notebook connections, or none. */
export type Notice = (diagnostics: ReadonlyArray<Diagnostic>) => void;

export class Readiness {
  readonly #root: HTMLElement;
  readonly #notice: Notice;
  #noticed = "[]";
  readonly #hosts = new Map<
    Element,
    {
      readonly source: string | null;
      readonly phase: Phase;
      readonly diagnostic: Diagnostic | null;
    }
  >();
  readonly #connections = new Map<string | null, ConnectionReport>();
  readonly #waiters: Array<() => void> = [];
  readonly #entering: Array<() => void> = [];
  readonly #sourceWaiters = new Map<string, Array<{ resolve: () => void; waiting: boolean }>>();
  readonly #pageErrors: Array<Diagnostic> = [];
  #unrecorded = false;
  readonly #listeners = new Set<(diagnostics: ReadonlyArray<Diagnostic>) => void>();
  #reported = "[]";
  // Pages mount their hosts after the runtime module runs, so the page stays
  // `connecting` until a host or the connection first reports.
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
   * Write a host's phase to its `data-state` and `aria-busy`, its failure's
   * code to `data-marimo-diagnostic-code`, and the Lens attributes of what
   * it shows, and count the phase and failure toward the page's state.
   */
  report(host: Element, report: HostReport): void {
    const { phase, failure, scope, target, lens, source = null } = report;
    host.setAttribute("data-state", phase);
    if (BUSY[scope].has(phase)) {
      host.setAttribute("aria-busy", "true");
    } else {
      host.removeAttribute("aria-busy");
    }
    if (failure === null) {
      host.removeAttribute("data-marimo-diagnostic-code");
    } else {
      host.setAttribute("data-marimo-diagnostic-code", failure.code);
    }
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
        source: source ?? undefined,
      };
    } else if (phase === "missing") {
      diagnostic = { ...missing(scope, target), source: source ?? undefined };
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

  /** Wait for the page, or one named source, to settle after its next update. */
  entered(source: string | null = null): Promise<void> {
    return new Promise((resolve) => {
      if (source === null) {
        this.#entering.push(resolve);
        return;
      }
      const waiters = this.#sourceWaiters.get(source) ?? [];
      waiters.push({ resolve, waiting: false });
      this.#sourceWaiters.set(source, waiters);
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
      ...this.#pageErrors,
      ...[...this.#hosts.values()].flatMap(({ diagnostic }) =>
        diagnostic === null ? [] : [diagnostic],
      ),
    ];
    return all.slice(0, DIAGNOSTIC_LIMIT);
  }

  /** The diagnostics with scope `runtime`, which the page's notice shows. */
  #connectionDiagnostics(): ReadonlyArray<Diagnostic> {
    return [
      ...[...this.#connections.values()].flatMap(({ diagnostic }) =>
        diagnostic === null ? [] : [diagnostic],
      ),
      ...(this.#unrecorded ? [UNRECORDED] : []),
    ];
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
    const connections = new Set(Array.from(this.#connections.values(), ({ state }) => state));
    const hosts = Array.from(this.#hosts.values());
    for (const [source, waiters] of this.#sourceWaiters) {
      const connection = this.#connections.get(source)?.state ?? "closed";
      const state = pageState(
        connection,
        hosts.filter((host) => host.source === source).map(({ phase }) => phase),
      );
      const remaining = waiters.filter((waiter) => {
        if (connection === "closed" || state === "error" || (state === "ready" && waiter.waiting)) {
          waiter.resolve();
          return false;
        }
        if (state !== "ready") {
          waiter.waiting = true;
        }
        return true;
      });
      if (remaining.length === 0) {
        this.#sourceWaiters.delete(source);
      } else {
        this.#sourceWaiters.set(source, remaining);
      }
    }
    const next = this.#started
      ? pageState(
          connectionOrder.find((state) => connections.has(state)) ?? "live",
          hosts.map(({ phase }) => phase),
        )
      : "connecting";
    const entered = next !== this.#state;
    if (entered) {
      this.#state = next;
      this.#root.setAttribute("data-marimo-studio-state", next);
    }
    const noticed = this.#connectionDiagnostics();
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
      this.#root.ownerDocument.dispatchEvent(new CustomEvent("marimo-studio:idle"));
    }
    for (const resolve of this.#waiters.splice(0)) {
      resolve();
    }
    if (entered) {
      for (const resolve of this.#entering.splice(0)) {
        resolve();
      }
    }
  }
}
