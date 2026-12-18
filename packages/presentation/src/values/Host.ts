/**
 * `mo-value="..."`: any element that shows one notebook value, a value the
 * view's `view.toml` declares or a selector, read by its host name in
 * `DATA_ACCEPT`.
 *
 * The host writes the decoded value into its text content: a scalar as
 * text, `null` as an empty string, an array or object as compact JSON, and
 * a table as its size. Its non-enumerable, read-only `marimoValue` property
 * holds the decoded value, a JSON value or a Flechette table, and each host
 * receives its own copy of a JSON value. `marimo-value-updated` fires when
 * the value changes and `marimo-value-error` when the host enters an error,
 * which clears `marimoValue`. Changing `mo-value` retargets the element.
 *
 * @module
 */
import { DATA_ACCEPT, hostName } from "@marimo-studio/protocol/experimental/ValueNames";
import { Effect } from "effect";

import type { Connection } from "../Connection.ts";
import type { Problem } from "../problems.ts";
import type { Readiness } from "../Readiness.ts";
import type { Decoded } from "./Decode.ts";
import type { Visible } from "./Driver.ts";
import type { Declared } from "./Target.ts";

import { dispatchHost } from "../Readiness.ts";
import { ARROW_LIMIT, text } from "./Decode.ts";
import { follow, visible } from "./Driver.ts";
import * as Lifecycle from "./Lifecycle.ts";
import * as Reads from "./Reads.ts";
import { rootOf } from "./Target.ts";

export const ATTRIBUTE = "mo-value";

export interface Dependencies {
  readonly connection: Connection;
  readonly readiness: Readiness;
  /** The variable each value the view declares reads. */
  readonly declared: Declared;
}

/** The detail of `marimo-value-error`. */
export interface ValueError {
  readonly selector: string;
  readonly code: string;
  readonly message: string;
  readonly hint?: string;
}

/** A JSON value in a copy of its own, and a table as it is. */
const snapshot = (decoded: Decoded) =>
  decoded.codec === "json-v1" ? structuredClone(decoded.value) : decoded.value;

const ERROR_ATTRIBUTES = [
  "data-marimo-error",
  "data-marimo-error-code",
  "data-marimo-diagnostic-hint",
] as const;

class ValueHost {
  readonly #element: HTMLElement;
  readonly #dependencies: Dependencies;
  #state: Lifecycle.State = Lifecycle.initial;
  #selector = "";
  #value: unknown = undefined;
  #release: (() => void) | null = null;

  constructor(element: HTMLElement, dependencies: Dependencies) {
    this.#element = element;
    this.#dependencies = dependencies;
    Object.defineProperty(element, "marimoValue", {
      configurable: true,
      enumerable: false,
      get: () => this.#value,
    });
  }

  get selector(): string {
    return this.#selector;
  }

  start(): void {
    this.#selector = this.#element.getAttribute(ATTRIBUTE) ?? "";
    const resolved = rootOf(this.#dependencies.declared, this.#selector);
    if (resolved.kind === "invalid") {
      this.#apply(
        Lifecycle.Message.Observed({
          target: {
            kind: "unavailable",
            failure: { code: resolved.code, message: resolved.message },
          },
        }),
      );
      return;
    }
    const lease = this.#dependencies.connection.hold();
    this.#release = lease.release;
    const name = hostName(this.#selector, DATA_ACCEPT);
    lease.run(
      Reads.Service.use((reads) =>
        follow<Decoded>({
          root: resolved.root,
          fold: (message) => this.#fold(message),
          read: (key, attempt) =>
            reads.value({ key, attempt, name, accept: DATA_ACCEPT, limit: ARROW_LIMIT }),
          perform: (effects) => Effect.sync(() => this.#perform(effects)),
        }),
      ),
      (failure) =>
        this.#apply(Lifecycle.Message.Observed({ target: { kind: "unavailable", failure } })),
    );
    this.#write();
  }

  /** Stop following the target, and start over with the element's selector. */
  retarget(): void {
    this.#stop();
    this.#apply(Lifecycle.Message.Retargeted());
    this.start();
  }

  /** Stop following the target and empty the element. */
  release(): void {
    this.#stop();
    this.#apply(Lifecycle.Message.Released());
    this.#dependencies.readiness.forget(this.#element);
  }

  #stop(): void {
    this.#release?.();
    this.#release = null;
  }

  #fold(message: Lifecycle.Message<Decoded>): ReadonlyArray<Lifecycle.Effect<Decoded>> {
    const { state, effects } = Lifecycle.transition(this.#state, message);
    this.#state = state;
    return effects;
  }

  /** Fold a message that arrives outside a running lifecycle, whose reads have stopped. */
  #apply(message: Lifecycle.Message<Decoded>): void {
    this.#perform(visible(this.#fold(message)));
  }

  #perform(effects: ReadonlyArray<Visible<Decoded>>): void {
    for (const effect of effects) {
      this.#show(effect);
    }
    this.#write();
  }

  #show(effect: Visible<Decoded>): void {
    const element = this.#element;
    switch (effect._tag) {
      case "Show":
        this.#value = snapshot(effect.payload);
        element.textContent = text(effect.payload);
        return;
      case "Clear":
        this.#value = undefined;
        element.textContent = "";
        return;
      case "Ready":
        if (effect.changed) {
          dispatchHost(element, "marimo-value-updated", {
            selector: this.#selector,
            value: this.#value,
          });
        }
        return;
      case "Failed":
        dispatchHost(element, "marimo-value-error", this.#errorDetail(effect.failure));
        return;
    }
  }

  #errorDetail(failure: Problem): ValueError {
    const detail = { selector: this.#selector, code: failure.code, message: failure.message };
    return failure.hint === undefined ? detail : { ...detail, hint: failure.hint };
  }

  #write(): void {
    const element = this.#element;
    const state = this.#state;
    const phase = Lifecycle.phase(state);
    const failure = phase === "error" ? (state.failed?.failure ?? null) : null;
    // Starters read a failure that happened before their listeners attached.
    for (const attribute of ERROR_ATTRIBUTES) {
      element.removeAttribute(attribute);
    }
    if (failure !== null) {
      element.setAttribute("data-marimo-error", failure.message);
      element.setAttribute("data-marimo-error-code", failure.code);
      if (failure.hint !== undefined) {
        element.setAttribute("data-marimo-diagnostic-hint", failure.hint);
      }
    }
    this.#dependencies.readiness.report(element, {
      phase,
      failure,
      scope: "value",
      target: this.#selector,
      lens: { source: Lifecycle.source(state, this.#selector), label: this.#selector },
    });
  }
}

const visit = (node: Node, callback: (element: HTMLElement) => void) => {
  if (!(node instanceof HTMLElement)) {
    return;
  }
  if (node.hasAttribute(ATTRIBUTE)) {
    callback(node);
  }
  for (const element of node.querySelectorAll<HTMLElement>(`[${ATTRIBUTE}]`)) {
    callback(element);
  }
};

/**
 * Follow every `mo-value` host in `root`'s document until the returned
 * function stops it.
 */
export function start(root: HTMLElement, dependencies: Dependencies): () => void {
  const hosts = new Map<HTMLElement, ValueHost>();
  const connect = (element: HTMLElement) => {
    if (hosts.has(element) || !element.isConnected || !element.hasAttribute(ATTRIBUTE)) {
      return;
    }
    const host = new ValueHost(element, dependencies);
    hosts.set(element, host);
    host.start();
  };
  const disconnect = (element: HTMLElement) => {
    const host = hosts.get(element);
    if (host === undefined || (element.isConnected && element.hasAttribute(ATTRIBUTE))) {
      return;
    }
    hosts.delete(element);
    host.release();
  };
  const observer = new MutationObserver((records) => {
    for (const record of records) {
      if (record.type === "attributes") {
        if (!(record.target instanceof HTMLElement)) {
          continue;
        }
        const host = hosts.get(record.target);
        if (host === undefined) {
          connect(record.target);
        } else if (!record.target.hasAttribute(ATTRIBUTE)) {
          disconnect(record.target);
        } else if (record.target.getAttribute(ATTRIBUTE) !== host.selector) {
          host.retarget();
        }
        continue;
      }
      for (const node of record.removedNodes) {
        visit(node, disconnect);
      }
      for (const node of record.addedNodes) {
        visit(node, connect);
      }
    }
  });
  observer.observe(root, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: [ATTRIBUTE],
  });
  visit(root, connect);
  return () => {
    observer.disconnect();
    for (const [element, host] of hosts) {
      hosts.delete(element);
      host.release();
    }
  };
}
