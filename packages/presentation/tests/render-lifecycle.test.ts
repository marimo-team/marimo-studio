import type * as Render from "@marimo-studio/protocol/Render";

import { describe, it } from "@effect/vitest";
import { Schema } from "effect";

import type { Snapshot } from "../src/renders/Records.ts";

import * as Lifecycle from "../src/renders/Lifecycle.ts";

/**
 * What the view's render records report for `main.typ`, and how each
 * presentation the host started ends. A bundle is one of three, and a
 * presentation can finish after the host dropped it, as a slow one would.
 */
const Command = Schema.Union([
  Schema.TaggedStruct("Publish", {
    status: Schema.Literals(["rendering", "ready", "failed"]),
    bundle: Schema.NullOr(Schema.Literals(["a", "b", "c"])),
  }),
  Schema.TaggedStruct("Reconnect", {}),
  Schema.TaggedStruct("Finish", { ok: Schema.Boolean }),
  Schema.TaggedStruct("FinishDropped", {}),
]);
type Command = typeof Command.Type;

const SOURCE = "main.typ";
const base = new URL("https://studio.test/view/");

const bundle = (id: string): Render.RenderBundle => ({
  // SAFETY: 64 repetitions of one hex digit are a SHA-256 digest's shape.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  id: id.repeat(64) as Render.RenderBundle["id"],
  main: "report.pdf",
  preview: null,
  files: [{ path: "report.pdf", media_type: "application/pdf", size: 3, url: `${id}/report.pdf` }],
  regions: [],
  warnings: [],
  absent: [],
  reads: [],
});

const failure = {
  code: "typst-compile-error",
  severity: "error" as const,
  message: "unknown variable: rooms",
  hint: "Fix main.typ.",
  source: null,
};

const publish = (status: Command & { readonly _tag: "Publish" }): Snapshot => ({
  ready: true,
  renders: new Map([
    [
      SOURCE,
      {
        source: SOURCE,
        state:
          status.status === "failed"
            ? { status: "failed", diagnostics: [failure] }
            : { status: status.status },
        bundle: status.bundle === null ? null : bundle(status.bundle),
      },
    ],
  ]),
  base,
});

/**
 * Drive one host's lifecycle and perform its effects on a model of the page.
 * After every step a ready host shows the bundle of its ready record,
 * `marimo-output-error` fires exactly when the host enters `error`, and
 * `marimo-output-ready` fires once and before any `marimo-output-updated`.
 * The record's bundle is on screen or on its way, so a presentation that
 * finishes after the record moved on never replaces it. Once the
 * records settle on a ready bundle and its presentation finishes, the host is
 * ready with that bundle.
 */
const holds = (commands: ReadonlyArray<Command>): boolean => {
  let state = Lifecycle.initial(SOURCE);
  // The presentation on its way, and the ones the host dropped.
  let presenting: Lifecycle.Shown | null = null;
  const dropped: Array<Lifecycle.Shown> = [];
  const events: Array<string> = [];

  const apply = (message: Lifecycle.Message): boolean => {
    const before = Lifecycle.phase(state);
    const step = Lifecycle.transition(state, message);
    const after = Lifecycle.phase(step.state);
    const errors = step.effects.filter(
      (effect) => effect._tag === "Dispatch" && effect.type === "marimo-output-error",
    ).length;
    if (errors !== (before !== "error" && after === "error" ? 1 : 0)) {
      return false;
    }
    state = step.state;
    for (const effect of step.effects) {
      switch (effect._tag) {
        case "Present":
          if (presenting !== null) {
            dropped.push(presenting);
          }
          presenting = effect.shown;
          break;
        case "Abort":
          if (presenting !== null) {
            dropped.push(presenting);
          }
          presenting = null;
          break;
        case "Dispatch":
          events.push(effect.type);
          break;
        case "Regions":
          break;
      }
    }
    const swaps = events.filter((type) => type !== "marimo-output-error");
    if (swaps.some((type, index) => (type === "marimo-output-ready") !== (index === 0))) {
      return false;
    }
    const { status } = state;
    const wanted = status._tag === "Following" ? status.record.bundle?.id : undefined;
    // The record's bundle is on screen or on its way, never one it left behind.
    if (wanted !== undefined && state.shown?.bundle.id !== wanted && state.showing !== wanted) {
      return false;
    }
    return (
      after !== "ready" ||
      (status._tag === "Following" &&
        status.record.state.status === "ready" &&
        state.shown?.bundle.id === wanted)
    );
  };

  const finish = (ok: boolean): boolean => {
    const shown = presenting;
    if (shown === null) {
      return true;
    }
    presenting = null;
    return apply(
      ok
        ? Lifecycle.Message.Presented({ shown })
        : Lifecycle.Message.Unpresentable({ bundle: shown.bundle.id, message: "Gone." }),
    );
  };

  for (const command of commands) {
    let held = true;
    switch (command._tag) {
      case "Publish":
        held = apply(Lifecycle.Message.Records({ snapshot: publish(command) }));
        break;
      case "Reconnect":
        held = apply(
          Lifecycle.Message.Records({ snapshot: { ready: false, renders: new Map(), base } }),
        );
        break;
      case "Finish":
        held = finish(command.ok);
        break;
      case "FinishDropped": {
        const shown = dropped.shift();
        held = shown === undefined || apply(Lifecycle.Message.Presented({ shown }));
        break;
      }
    }
    if (!held) {
      return false;
    }
  }
  // The records settle on a ready bundle, and its presentation finishes.
  const last = publish({ _tag: "Publish", status: "ready", bundle: "c" });
  if (!apply(Lifecycle.Message.Records({ snapshot: last })) || !finish(true)) {
    return false;
  }
  return Lifecycle.phase(state) === "ready" && state.shown?.bundle.id === bundle("c").id;
};

describe("a render host's lifecycle", () => {
  it.prop(
    "shows its record's ready bundle and fires each event once per entry",
    [Schema.Array(Command).check(Schema.isMaxLength(30))],
    ([commands]) => holds(commands),
    { arbitrary: { runs: 5000, size: 30 } },
  );
});
