/**
 * Presentation readiness: one state for the page's notebook connection and
 * every mounted host, written to `<html data-marimo-studio-state>`.
 *
 * The page is `connecting` until the notebook's first `ready`, `loading`
 * while it reconnects or while a host waits for a result, `ready` once every
 * host shows its result, an error, or a missing target, and `error` when the
 * connection failed for good. `marimo-studio:runtime-ready` fires on the
 * document each time the connection becomes live, and `marimo-studio:idle`
 * each time the page becomes `ready`.
 *
 * @module
 */
import type { Freshness } from "@marimo-studio/notebook/Freshness";

import type { Source } from "./Lens.ts";
import type { Problem } from "./problems.ts";

import * as Lens from "./Lens.ts";

/** A host's lifecycle phase, as its `data-state` reports it. */
export type Phase = "connecting" | "loading" | "updating" | "ready" | "missing" | "error";

export type PageState = "connecting" | "loading" | "ready" | "error";

export type ConnectionState = "closed" | "connecting" | "live" | "reconnecting" | "failed";

/** Report a state of the notebook connection that `Readiness.connect` started. */
export type Report = (state: ConnectionState, diagnostic?: Diagnostic | null) => void;

/** One problem the page carries, as `marimoStudio.diagnostics()` lists it. */
export interface Diagnostic {
  readonly code: string;
  readonly message: string;
  readonly hint?: string | undefined;
  readonly severity: "error" | "warning";
  /** `runtime` for the notebook connection, or the kind of the host it concerns. */
  readonly scope: "runtime" | "cell" | "output" | "value";
  /** The host's cell name or value selector. */
  readonly target?: string | undefined;
}

/** What a host shows, as `Readiness.report` writes it. */
export interface HostReport {
  readonly phase: Phase;
  /** Why the host shows an error, while its phase is `error`. */
  readonly failure: Problem | null;
  /** Whether the result the host shows is outdated, or null without one to compare. */
  readonly freshness?: Freshness | null | undefined;
  readonly scope: "cell" | "output" | "value";
  /** The host's cell name, value selector, or render source. */
  readonly target?: string | undefined;
  /** The notebook source of what the host shows, and the label Lens names it by. */
  readonly lens?: { readonly source: Source | null; readonly label: string } | undefined;
}

// A cell keeps its previous result on screen while it runs again, so an
// updating cell is not busy.
const BUSY: Readonly<Record<HostReport["scope"], ReadonlySet<Phase>>> = {
  cell: new Set(["connecting", "loading"]),
  output: new Set(["connecting", "loading", "updating"]),
  value: new Set(["connecting", "loading", "updating"]),
};

/** Dispatch a host event that bubbles and crosses shadow boundaries. */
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

export function pageState(connection: ConnectionState, phases: Iterable<Phase>): PageState {
  if (connection === "failed") {
    return "error";
  }
  if (connection === "connecting") {
    return "connecting";
  }
  if (connection === "reconnecting") {
    return "loading";
  }
  for (const phase of phases) {
    if (phase === "connecting" || phase === "loading" || phase === "updating") {
      return "loading";
    }
  }
  return "ready";
}

export class Readiness {
  readonly #root: HTMLElement;
  readonly #hosts = new Map<
    Element,
    { readonly phase: Phase; readonly diagnostic: Diagnostic | null }
  >();
  readonly #waiters: Array<() => void> = [];
  readonly #entering: Array<() => void> = [];
  #connection: ConnectionState = "closed";
  /** The connection whose reports the page follows. */
  #owner: symbol | null = null;
  // Pages mount their hosts after the runtime module runs, so the page stays
  // `connecting` until a host or the connection first reports.
  #started = false;
  #connectionDiagnostic: Diagnostic | null = null;
  #state: PageState | undefined;
  #scheduled = false;

  constructor(root: HTMLElement) {
    this.#root = root;
    this.#schedule();
  }

  get state(): PageState | undefined {
    return this.#state;
  }

  /**
   * Follow a notebook connection the page opens: the page's connection is
   * `connecting` now, and the returned function reports its later states.
   * The next connection takes over, and the page ignores this one's reports
   * from then on.
   */
  connect(): Report {
    const owner = Symbol("connection");
    this.#owner = owner;
    this.#setConnection("connecting", null);
    return (state, diagnostic = null) => {
      if (this.#owner === owner) {
        this.#setConnection(state, diagnostic);
      }
    };
  }

  #setConnection(state: ConnectionState, diagnostic: Diagnostic | null): void {
    const previous = this.#connection;
    this.#started = true;
    this.#connection = state;
    this.#connectionDiagnostic = diagnostic;
    if (state === "live" && previous !== "live") {
      this.#root.ownerDocument.dispatchEvent(new CustomEvent("marimo-studio:runtime-ready"));
    }
    this.#schedule();
  }

  /**
   * Write a host's phase to its `data-state` and `aria-busy`, its result's
   * freshness to `data-freshness` and `data-freshness-reason`, its failure's
   * code to `data-marimo-diagnostic-code`, and the Lens attributes of what
   * it shows, and count the phase and failure toward the page's state.
   */
  report(host: Element, report: HostReport): void {
    const { phase, failure, freshness, scope, target, lens } = report;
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
    if (lens !== undefined) {
      Lens.mark(host, lens.source, lens.label);
    }
    const diagnostic: Diagnostic | null =
      failure === null
        ? null
        : {
            code: failure.code,
            message: failure.message,
            hint: failure.hint,
            severity: "error",
            scope,
            target,
          };
    this.#started = true;
    this.#hosts.set(host, { phase, diagnostic });
    this.#schedule();
  }

  forget(host: Element): void {
    if (this.#hosts.delete(host)) {
      this.#schedule();
    }
  }

  /** Resolve the next time the page becomes `ready` from another state. */
  entered(): Promise<void> {
    return new Promise((resolve) => {
      this.#entering.push(resolve);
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
      ...(this.#connectionDiagnostic === null ? [] : [this.#connectionDiagnostic]),
      ...[...this.#hosts.values()].flatMap(({ diagnostic }) =>
        diagnostic === null ? [] : [diagnostic],
      ),
    ];
    return all.slice(0, DIAGNOSTIC_LIMIT);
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
    const next = this.#started
      ? pageState(
          this.#connection,
          [...this.#hosts.values()].map(({ phase }) => phase),
        )
      : "connecting";
    const entered = next !== this.#state;
    if (entered) {
      this.#state = next;
      this.#root.setAttribute("data-marimo-studio-state", next);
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
