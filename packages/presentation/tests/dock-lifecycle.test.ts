import { describe, it } from "@effect/vitest";
import { Schema } from "effect";

import * as Dock from "../src/dock/Lifecycle.ts";

/**
 * What the notebook stream reports and how reads answer. A runtime that
 * restarts gets a new id, as marimo gives each runtime its own. A stale
 * answer names a runtime other than the one the stream reports. A runtime
 * without a Lens either can import marimo-lens or cannot.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Ready", {
    offered: Schema.Boolean,
    runtime: Schema.Literals(["same", "new", "none"]),
  }),
  Schema.TaggedStruct("Restart", {}),
  Schema.TaggedStruct("End", {}),
  Schema.TaggedStruct("RunCompleted", {}),
  Schema.TaggedStruct("AnswerDock", { version: Schema.Literals([0, 1]), stale: Schema.Boolean }),
  Schema.TaggedStruct("AnswerMissing", { installed: Schema.Boolean }),
  Schema.TaggedStruct("AnswerFailed", {}),
]);
type Command = typeof Command.Type;

const lens = (runtimeId: string, version: number) => ({
  mimetype: "text/html",
  data: `<marimo-anywidget data-runtime="${runtimeId}" data-version="${version}">`,
});
const runtimeOfMedia = (media: { readonly data: string }) =>
  /data-runtime="([^"]+)"/.exec(media.data)?.[1] ?? null;

type Media = ReturnType<typeof lens>;

/** What the dock's effects did to the page: the read on its way and the dock it mounted. */
interface Page {
  reading: boolean;
  reads: number;
  mounted: Media | null;
  /** Whether a run completed after the read on its way started. */
  ranDuringRead: boolean;
}

/**
 * Drive the dock's lifecycle and perform its effects on a model of the page.
 * After every step the page shows at most one dock, and only the dock of the
 * runtime the stream reports, and only while the notebook offers the read.
 * A dock stays mounted until the notebook stops offering it, its runtime
 * changes, or a read finds its Lens gone, so a `reset` or a run never mounts
 * the same Lens again. Once a read answers that the runtime cannot import
 * marimo-lens, no read starts until the runtime changes or the stream is
 * ready again, while a runtime that can import it and holds no Lens is read
 * again after each completed run, including a run that completed while a
 * read was on its way.
 */
const model = (commands: ReadonlyArray<Command>): boolean => {
  let state = Dock.initial;
  let offered = false;
  let runtime: string | null = null;
  // Whether the stream's runtime can import marimo-lens, as far as the reads tell.
  let installed = true;
  let runtimes = 0;
  const page: Page = { reading: false, reads: 0, mounted: null, ranDuringRead: false };
  // Whether the step's answer says the dock's Lens is gone.
  let gone = false;

  const apply = (message: Dock.Message): boolean => {
    const step = Dock.transition(state, message);
    state = step.state;
    for (const effect of step.effects) {
      switch (effect._tag) {
        case "Read":
          if (!offered || runtime === null || !installed) {
            return false;
          }
          page.reading = true;
          page.reads += 1;
          page.ranDuringRead = false;
          break;
        case "Cancel":
          if (!page.reading) {
            return false;
          }
          page.reading = false;
          break;
        case "Mount":
          if (page.mounted !== null) {
            return false;
          }
          page.mounted = effect.media;
          break;
        case "Replace":
          if (page.mounted === null) {
            return false;
          }
          page.mounted = effect.media;
          break;
        case "Unmount":
          if (page.mounted === null) {
            return false;
          }
          if (offered && runtimeOfMedia(page.mounted) === runtime && !gone) {
            return false;
          }
          page.mounted = null;
          break;
      }
    }
    return true;
  };

  for (const command of commands) {
    gone = false;
    let wantsRead = false;
    let answered: Media | null = null;
    switch (command._tag) {
      case "Ready": {
        offered = command.offered;
        installed = true;
        if (command.runtime === "new") {
          runtime = `rt-${(runtimes += 1)}`;
        } else if (command.runtime === "none") {
          runtime = null;
        }
        if (!apply(Dock.Message.Ready({ offered, runtimeId: runtime }))) {
          return false;
        }
        wantsRead = offered && runtime !== null;
        break;
      }
      case "Restart":
        runtime = `rt-${(runtimes += 1)}`;
        installed = true;
        if (!apply(Dock.Message.Runtime({ runtimeId: runtime }))) {
          return false;
        }
        wantsRead = offered;
        break;
      case "End":
        runtime = null;
        installed = true;
        if (!apply(Dock.Message.Runtime({ runtimeId: null }))) {
          return false;
        }
        break;
      case "RunCompleted": {
        const before = { ...page };
        if (page.reading) {
          page.ranDuringRead = true;
        }
        if (!apply(Dock.Message.RunCompleted())) {
          return false;
        }
        // A run leaves a shown dock alone.
        if (
          before.mounted !== null &&
          (page.mounted !== before.mounted || page.reads !== before.reads)
        ) {
          return false;
        }
        wantsRead =
          before.mounted === null && !before.reading && offered && runtime !== null && installed;
        break;
      }
      case "AnswerDock":
      case "AnswerMissing":
      case "AnswerFailed": {
        if (!page.reading || runtime === null) {
          continue;
        }
        page.reading = false;
        const ranDuringRead = page.ranDuringRead;
        let answer: Dock.Answer;
        if (command._tag === "AnswerDock") {
          const owner = command.stale ? "rt-elsewhere" : runtime;
          const media = lens(owner, command.version);
          answer = Dock.Answer.Dock({ runtimeId: owner, media });
          // The host's runtime is no longer the page's, whose Lens went with it.
          if (command.stale) {
            gone = true;
          } else {
            answered = media;
          }
        } else if (command._tag === "AnswerMissing") {
          answer = Dock.Answer.Missing({ installed: command.installed });
          gone = true;
          installed = command.installed;
        } else {
          answer = Dock.Answer.Failed();
        }
        if (!apply(Dock.Message.Answered({ answer }))) {
          return false;
        }
        // The run may have opened a Lens after the read looked.
        wantsRead = ranDuringRead && page.mounted === null && offered && installed;
        break;
      }
    }
    const { reading, mounted } = page;
    if (wantsRead && !reading) {
      return false;
    }
    if (answered !== null && mounted?.data !== answered.data) {
      return false;
    }
    if (!offered && (mounted !== null || reading)) {
      return false;
    }
    if (mounted !== null && runtimeOfMedia(mounted) !== runtime) {
      return false;
    }
  }
  return true;
};

describe("the Lens dock's lifecycle", () => {
  it.prop(
    "shows one dock, of the runtime the stream reports, kept while its Lens stays, read while one can appear",
    [Schema.Array(Command).check(Schema.isMaxLength(40))],
    ([commands]) => model(commands),
    { arbitrary: { runs: 10_000, size: 40 } },
  );
});
