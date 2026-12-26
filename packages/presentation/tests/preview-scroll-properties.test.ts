import { afterEach, it } from "@effect/vitest";
import { Schema } from "effect";
import { expect, vi } from "vite-plus/test";

import * as Revisions from "../src/Revisions.ts";
import * as ScrollPage from "./scroll-page.ts";

/** Where the user scrolls the frame on screen to. */
const Offset = Schema.Literals([0, 150, 900, 1850, 4000, 9000]);

/** What happens next in the Preview pane of one view. */
const Command = Schema.Union([
  // A new revision publishes, and the shell opens a hidden frame for it,
  // in place of a hidden frame it opened before.
  Schema.TaggedStruct("Publish", {}),
  // The hidden frame announces itself, and the shell shows it and drops the
  // frame it showed before.
  Schema.TaggedStruct("Show", {}),
  // The next cell, or every cell left, of the frame on screen or of the
  // hidden frame renders.
  Schema.TaggedStruct("Render", { hidden: Schema.Boolean, all: Schema.Boolean }),
  // The user scrolls the frame on screen with the wheel over the page.
  Schema.TaggedStruct("Wheel", { to: Offset }),
  // The user scrolls the frame on screen over a cell's own frame, so the
  // page sees the scroll and no input.
  Schema.TaggedStruct("Drag", { to: Offset }),
]);

const render = (page: ScrollPage.Page, all: boolean) => {
  for (const [name] of ScrollPage.CELLS) {
    if (page.window.document.querySelector(`[data-name="${name}"][data-final]`) !== null) {
      page.render(name);
      if (!all) {
        return;
      }
    }
  }
};

afterEach(() => {
  vi.unstubAllGlobals();
});

it.prop(
  "the frame on screen shows the place the user last left once its cells render",
  [Schema.Array(Command).check(Schema.isMaxLength(14))],
  ([commands]) => {
    const storage = ScrollPage.install();
    const open = () => ScrollPage.open(storage, ScrollPage.article(), Revisions.previewScroll);
    let shown = open();
    shown.show();
    let hidden: ScrollPage.Page | null = null;
    let left: ScrollPage.Place | null = null;
    for (const command of commands) {
      switch (command._tag) {
        case "Publish":
          hidden = open();
          break;
        case "Show":
          if (hidden !== null) {
            shown = hidden;
            hidden = null;
            shown.show();
          }
          break;
        case "Render":
          render(command.hidden && hidden !== null ? hidden : shown, command.all);
          break;
        case "Wheel":
        case "Drag": {
          const from = shown.scrollY;
          if (command._tag === "Wheel") {
            shown.wheel(command.to);
          } else {
            shown.scroll(command.to);
          }
          // A wheel that moves nothing leaves the place where it was.
          if (shown.scrollY !== from) {
            left = shown.place;
          }
          break;
        }
      }
      if (left !== null && shown.rendered) {
        expect(shown.place, `after ${JSON.stringify(commands)}`).toEqual(left);
      }
    }
  },
  // Each run lays out a page and replays up to 14 commands, which takes a
  // shared CI runner well past the default timeout.
  { arbitrary: { runs: 500 }, timeout: 120_000 },
);
