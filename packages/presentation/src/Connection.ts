/**
 * A notebook source's connection, shared by its hosts and by page code.
 *
 * The first `hold` opens it and the release of the last hold closes it. A
 * release closes it only after the current task, so a host that moves in the
 * DOM, and so disconnects and reconnects at once, keeps the connection.
 *
 * While it is open, the connection cuts the notebook's state to what the page
 * shows, follows it into the page's readiness, runs the notebook's Lens dock, and shares value reads
 * between the hosts and page code that hold it.
 *
 * @module
 */
import type * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import type * as State from "@marimo-studio/notebook/State";
import type { Fiber } from "effect";

import * as Notebook from "@marimo-studio/notebook/Notebook";
import { WidgetRead } from "@marimo-studio/protocol/Operations";
import { Cause, Effect, Exit, Layer, ManagedRuntime, Option, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import type { Problem } from "./problems.ts";
import type { ConnectionState, Diagnostic, Readiness, Report } from "./Readiness.ts";

import * as Dock from "./dock/Dock.ts";
import * as Grant from "./Grant.ts";
import { describe } from "./problems.ts";
import * as Reads from "./values/Reads.ts";

/** The adapters a page connects through, which its composition root names. */
export type Adapters = Notebook.Service | OutputRenderer.Service | AtomRegistry.AtomRegistry;

/** What hosts and page code reach on a connection. */
export type Services = Adapters | Reads.Service;

export interface Options {
  /** The adapters of each connection the page opens. */
  readonly adapters: () => Layer.Layer<Adapters>;
  /** The page's readiness, which follows each connection's state. */
  readonly readiness: Readiness;
  /** What of the notebook the page shows. */
  readonly grant: Grant.Grant;
  readonly source?: string | null | undefined;
  /** The element the notebook's Lens dock mounts at the end of. */
  readonly dock: HTMLElement | null;
}

export interface Lease {
  readonly runtime: ManagedRuntime.ManagedRuntime<Services, never>;
  /**
   * Run `work` on the connection until the lease is released. A failure
   * other than an interruption goes to `failed` as the problem it describes.
   */
  readonly run: (
    work: Effect.Effect<void, never, Services>,
    failed: (problem: Problem) => void,
  ) => void;
  /** Give up this hold and interrupt what it runs. Releasing twice does nothing. */
  readonly release: () => void;
}

/** The warning of a live notebook whose host lets no client read its controls. */
const unread: Diagnostic = {
  code: "controls-unread",
  message: "Controls show the values their cells rendered with: this host offers no control reads.",
  hint: "Let `marimo-studio open` start marimo, or open Studio in marimo's editor.",
  severity: "warning",
  scope: "runtime",
};

const classify = (
  result: AsyncResult.AsyncResult<State.State, Notebook.StreamError>,
): readonly [ConnectionState, Diagnostic | null] => {
  if (AsyncResult.isFailure(result) && !result.waiting) {
    return ["failed", { ...describe(result.cause), severity: "error", scope: "runtime" }];
  }
  const state = AsyncResult.isInitial(result) ? Option.none() : AsyncResult.value(result);
  if (Option.isNone(state)) {
    return ["connecting", null];
  }
  if (result.waiting) {
    return ["reconnecting", null];
  }
  const record = state.value.notebook;
  return ["live", record !== null && !record.operations.includes(WidgetRead) ? unread : null];
};

/** Report each state of the notebook's connection with `report`, until interrupted. */
const followState = Effect.fnUntraced(function* (report: Report) {
  const notebook = yield* Notebook.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  yield* AtomRegistry.toStream(registry, notebook.state).pipe(
    Stream.runForEach((result) => {
      const [state, diagnostic] = classify(result);
      if (state !== "live") {
        return Effect.sync(() => report(state, diagnostic));
      }
      // Hosts observe a new notebook state in tasks this publish schedules.
      // The page goes live after a second turn of the scheduler, once they
      // reported what they show, so it becomes ready only when they did.
      return Effect.yieldNow.pipe(
        Effect.andThen(Effect.yieldNow),
        Effect.andThen(
          Effect.sync(() => {
            const [now, diagnostic] = classify(registry.get(notebook.state));
            if (now === "live") {
              report("live", diagnostic);
            }
          }),
        ),
      );
    }),
  );
});

/** One connection's services over `adapters`, with its followers running. */
const connection = (options: Options, report: Report): Layer.Layer<Services> => {
  const adapters = Grant.layer(options.grant).pipe(Layer.provideMerge(options.adapters()));
  // Built before the adapters, so the page hears the connection close even
  // while the notebook has not settled.
  const closes = Layer.effectDiscard(
    Effect.addFinalizer(() => Effect.sync(() => report("closed"))),
  );
  const followers = Layer.effectDiscard(
    Effect.all(
      [
        options.dock === null ? Effect.void : Effect.forkScoped(Dock.follow(options.dock)),
        Effect.forkScoped(followState(report)),
      ],
      { concurrency: 1 },
    ),
  );
  return Layer.mergeAll(Reads.layer, followers).pipe(
    Layer.provideMerge(adapters),
    Layer.provideMerge(closes),
  );
};

interface Opened {
  readonly runtime: ManagedRuntime.ManagedRuntime<Services, never>;
  holds: number;
}

export class Connection {
  readonly #options: Options;
  #opened: Opened | undefined;

  constructor(options: Options) {
    this.#options = options;
  }

  /** What of the notebook the page shows. */
  get grant(): Grant.Grant {
    return this.#options.grant;
  }

  hold(): Lease {
    if (this.#opened === undefined) {
      const report = this.#options.readiness.connect(this.#options.source);
      // A connection that fails to open leaves no hold behind.
      const runtime = ManagedRuntime.make(connection(this.#options, report));
      // The runtime builds its services on first use. Build them now, so the
      // connection follows the notebook even before a lease runs anything.
      runtime.runFork(Effect.void).addObserver((exit) => {
        if (Exit.isFailure(exit) && !Cause.hasInterruptsOnly(exit.cause)) {
          report("failed", { ...describe(exit.cause), severity: "error", scope: "runtime" });
        }
      });
      this.#opened = { runtime, holds: 0 };
    }
    const opened = this.#opened;
    opened.holds += 1;
    const running = new Set<Fiber.Fiber<void>>();
    let released = false;
    return {
      runtime: opened.runtime,
      run: (work, failed) => {
        if (released) {
          return;
        }
        const fiber = opened.runtime.runFork(work);
        running.add(fiber);
        fiber.addObserver((exit) => {
          running.delete(fiber);
          if (!released && Exit.isFailure(exit) && !Cause.hasInterruptsOnly(exit.cause)) {
            failed(describe(exit.cause));
          }
        });
      },
      release: () => {
        if (released) {
          return;
        }
        released = true;
        for (const fiber of running) {
          fiber.interruptUnsafe();
        }
        opened.holds -= 1;
        queueMicrotask(() => this.#close(opened));
      },
    };
  }

  #close(opened: Opened): void {
    if (opened.holds > 0 || this.#opened !== opened) {
      return;
    }
    this.#opened = undefined;
    void opened.runtime.dispose();
  }
}
