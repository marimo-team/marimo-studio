/** The mark with the wordmark `marimo-studio` in PT Sans. @module */
import type { Theme } from "./Colors.ts";

import { colors } from "./Colors.ts";
import { BASELINE, BOX, drawings, shapes, svg } from "./Mark.ts";
import { round } from "./Round.ts";
import { outline, X_HEIGHT } from "./Text.ts";

export type Layout = "horizontal" | "stacked";

export interface Lockup {
  readonly width: number;
  readonly height: number;
  /** The shapes, whose ink touches every side of the box. */
  readonly content: string;
}

/** Lowercase letters stand on the bottom track and reach the top one. */
const { gap } = drawings.logo;
const SIZE = (2 * gap) / X_HEIGHT;
const MARK_TO_WORD = 38;
const MARK_ABOVE_WORD = 46;

/** PT Sans has no kerning for these pairs. The hyphen sits closer to both words. */
const kerning = { ma: -4, ar: -6, mo: -4, "o-": -26, "-s": -30, st: -4, tu: -4 };

const wordmark = (x: number, y: number, theme: Theme) => {
  const marimo = outline("marimo", x, y, { weight: "bold", size: SIZE, kerning });
  const between = (pair: "o-" | "-s") => (kerning[pair] * SIZE) / 1000;
  const regular = { weight: "regular", size: SIZE, kerning } as const;
  const hyphen = outline("-", marimo.end + between("o-"), y, regular);
  const studio = outline("studio", hyphen.end + between("-s"), y, regular);
  const { green, blue } = colors[theme];
  return {
    left: marimo.left,
    right: studio.right,
    shapes: `<path fill="${green}" d="${marimo.path}${hyphen.path}"/><path fill="${blue}" d="${studio.path}"/>`,
  };
};

const draw: Readonly<Record<Layout, (theme: Theme) => Lockup>> = {
  horizontal: (theme) => {
    const word = wordmark(BOX + MARK_TO_WORD, BASELINE, theme);
    return {
      width: word.right,
      height: BOX,
      content: shapes("logo", colors[theme]) + word.shapes,
    };
  },
  stacked: (theme) => {
    const scale = 1.7;
    const mark = BOX * scale;
    const ascender = 0.74 * SIZE;
    const baseline = mark + MARK_ABOVE_WORD + ascender;
    const origin = wordmark(0, baseline, theme);
    const word = wordmark(-origin.left, baseline, theme);
    const left = (word.right - mark) / 2;
    return {
      width: word.right,
      height: baseline + 0.02 * SIZE,
      content: `<g transform="translate(${round(left)})scale(${scale})">${shapes("logo", colors[theme])}</g>${word.shapes}`,
    };
  },
};

export const lockup = (layout: Layout, theme: Theme): Lockup => draw[layout](theme);

export const lockupSvg = (layout: Layout, theme: Theme): string => {
  const { width, height, content } = lockup(layout, theme);
  return svg(width, height, content);
};
