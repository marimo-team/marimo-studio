import { describe, expect, it } from "@effect/vitest";
import { Arbitrary, Schema } from "effect";

import { changedRanges } from "../src/ui/changedRanges.ts";

/** `before` with each changed range replaced by its text in `after`, as an editor applies them. */
const applied = (before: string, after: string): string => {
  let text = "";
  let at = 0;
  for (const { fromA, toA, fromB, toB } of changedRanges(before, after)) {
    expect(fromA).toBeGreaterThanOrEqual(at);
    text += before.slice(at, fromA) + after.slice(fromB, toB);
    at = toA;
  }
  return text + before.slice(at);
};

const changes = (before: string, after: string) =>
  changedRanges(before, after).map(({ fromA, toA, fromB, toB }) => [
    before.slice(fromA, toA),
    after.slice(fromB, toB),
  ]);

const Part = Schema.Literals([
  "<div>\n",
  "</div>\n",
  "\n",
  "total 1\n",
  "total 2\n",
  "totals",
  "é😀",
  "😁\n",
]);

/** Text whose lines repeat, share words, and may end without a line break. */
const text = Arbitrary.map(Arbitrary.array(Arbitrary.schema(Part), { maxLength: 12 }), (parts) =>
  parts.join(""),
);

describe("changedRanges", () => {
  it.prop("the ranges turn one version into the other", [text, text], ([before, after]) => {
    expect(applied(before, after)).toBe(after);
  });

  it("text that both versions hold between two changes stays in place", () => {
    expect(changes("top\nmine\nend\n", "new top\nmine\nend here\n")).toEqual([
      ["", "new "],
      ["", " here"],
    ]);
  });

  it("a changed word is one change, though the words share letters", () => {
    expect(changes("<p>mine</p>\n", "<p>a minor line</p>\n")).toEqual([["mine", "a minor line"]]);
    expect(changes("<p>😀</p>\n", "<p>😁</p>\n")).toEqual([["😀", "😁"]]);
  });

  it("two different blocks do not match by their closing tag", () => {
    expect(
      changes("a\n<ul>\none\n</ul>\n<b>\n</ul>\nz\n", "a\n<ol>\ntwo\n</ul>\n<i>\n</ul>\nz\n"),
    ).toHaveLength(1);
  });
});
