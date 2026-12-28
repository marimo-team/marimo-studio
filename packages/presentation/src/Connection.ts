/**
 * A notebook source's connection, shared by its hosts and by page code.
 *
 * The first `hold` opens it and the release of the last hold closes it. A
 * release closes it only after the current task, so a host that moves in the
 * DOM, and so disconnects and reconnects at once, keeps the connection.
 *
 * While it is open, the connection cuts the notebook's state to what the page
 * shows and follows it through the lifecycle in `connection/Lifecycle.ts`
 * into the page's readiness, with the lifecycle's deadlines on the
 * connection's clock. It also runs the notebook's Lens dock and shares value
 * reads between the hosts and page code that hold it.
 *
 * @module
 */
import type * as OutputRenderer from "@marimo-studio/notebook/OutputRenderer";
import type * as State from "@marimo-studio/notebook/State";
import type * as Widgets from "@marimo-studio/notebook/Widgets";
import type { Fiber } from "effect";

import * as Notebook from "@marimo-studio/notebook/Notebook";
import { WidgetRead } from "@marimo-studio/protocol/Operations";
import { Cause, Clock, Effect, Exit, Layer, ManagedRuntime, Option, Queue, Stream } from "effect";
import { AsyncResult, AtomRegistry } from "effect/reactivity";

import type { Problem } from "./problems.ts";
import type { Diagnostic, Readiness, Report } from "./Readiness.ts";

import * as Lifecycle from "./connection/Lifecycle.ts";
import * as Dock from "./dock/Dock.ts";
import * as Grant from "./Grant.ts";
import { CONTROLS_HINT, describe } from "./problems.ts";
import * as Reads from "./values/Reads.ts";

/** The adapters a page connects through, which its composition root names. */
export type Adapters =
  | Notebook.Service
  | OutputRenderer.Service
  | Widgets.Service
  | AtomRegistry.AtomRegistry;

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
  /**
   * Whether the notebook runs on a host the page does not control, where it
   * may have no runtime. False for a recording or a notebook the page runs.
   */
  readonly hosted?: boolean | undefined;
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
  message:
    "Controls show the values their cells rendered with: this marimo offers no control reads.",
  hint: CONTROLS_HINT,
  severity: "warning",
  scope: "runtime",
};

/**
 * What the notebook's state at `at` tells the connection's lifecycle, and
 * whether a live notebook's host offers no control reads.
 */
const message = (
  result: AsyncResult.AsyncResult<State.State, Notebook.StreamError>,
  at: number,
  hosted: boolean,
): readonly [Lifecycle.Message, boolean] => {
  if (AsyncResult.isFailure(result) && !result.waiting) {
    return [Lifecycle.Message.Ended({ failure: describe(result.cause) }), false];
  }
  const failure = AsyncResult.isFailure(result) ? describe(result.cause) : null;
  const value = AsyncResult.value(result);
  if (result.waiting || Option.isNone(value)) {
    return [Lifecycle.Message.Down({ at, failure }), false];
  }
  const { runtime, notebook } = value.value;
  return [
    Lifecycle.Message.Ready({
      at,
      running: !hosted || (runtime !== null && runtime.state.status !== "ended"),
      runnable: notebook?.operations.includes("runtime.run") ?? false,
    }),
    notebook !== null && !notebook.operations.includes(WidgetRead),
  ];
};

/**
 * Report each state of the notebook's connection with `report`, until
 * interrupted. The lifecycle hears every state the notebook publishes and
 * the clock at each of its deadlines.
 */
const followState = Effect.fnUntraced(function* (report: Report, hosted: boolean) {
  const notebook = yield* Notebook.Service;
  const registry = yield* AtomRegistry.AtomRegistry;
  const messages = yield* Queue.unbounded<readonly [Lifecycle.Message, boolean]>();
  yield* Effect.forkScoped(
    AtomRegistry.toStream(registry, notebook.state).pipe(
      Stream.runForEach((result) =>
        Effect.flatMap(Clock.currentTimeMillis, (at) =>
          Queue.offer(messages, message(result, at, hosted)),
        ),
      ),
    ),
  );
  let state = Lifecycle.initial;
  let controlsUnread = false;
  let shown: string | undefined;
  while (true) {
    const due = Lifecycle.deadline(state);
    const next =
      due === null
        ? yield* Queue.take(messages)
        : yield* Queue.take(messages).pipe(
            Effect.timeoutOption(Math.max(0, due - (yield* Clock.currentTimeMillis))),
            Effect.flatMap(
              Option.match({
                onSome: Effect.succeed,
                onNone: () =>
                  Effect.map(
                    Clock.currentTimeMillis,
                    (at) => [Lifecycle.Message.Tick({ at }), controlsUnread] as const,
                  ),
              }),
            ),
          );
    state = Lifecycle.transition(state, next[0]);
    controlsUnread = next[1];
    const [connection, reported] = Lifecycle.report(state);
    const diagnostic =
      connection === "live" && reported === null && controlsUnread ? unread : reported;
    const key = JSON.stringify([connection, diagnostic]);
    if (key === shown) {
      continue;
    }
    if (connection === "live" && Queue.sizeUnsafe(messages) === 0) {
      // Hosts observe a new notebook state in tasks its publish schedules.
      // The page goes live after a second turn of the scheduler, once they
      // reported what they show, so it becomes ready only when they did.
      yield* Effect.yieldNow;
      yield* Effect.yieldNow;
    }
    if (Queue.sizeUnsafe(messages) > 0) {
      continue;
    }
    shown = key;
    report(connection, diagnostic);
  }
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
        Effect.forkScoped(followState(report, options.hosted ?? false)),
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
