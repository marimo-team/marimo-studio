/**
 * The Studio mark: sliders inside marimo's ring. The logo has the ring of
 * marimo's logo, and the icon has the bolder one of marimo's tab icon.
 *
 * @module
 */
import type { Palette, Theme } from "./Colors.ts";
import type { Ring } from "./Ring.ts";

import { colors } from "./Colors.ts";
import { bold, fine } from "./Ring.ts";
import { round } from "./Round.ts";

/** `logo` for 48 pixels and up, and `icon` for anything smaller. */
export type Drawing = "logo" | "icon";

/** Side of the square box each drawing fills. */
export const BOX = 256;

interface Shapes {
  readonly ring: Ring;
  /** Half the length of a track. */
  readonly reach: number;
  /** Distance between two tracks. */
  readonly gap: number;
  readonly stroke: number;
  /** Outer radius of a knob. */
  readonly knob: number;
  /** Each slider from the top, with its knob's place on the track from 0 to 1. */
  readonly sliders: ReadonlyArray<{ readonly place: number; readonly filled: boolean }>;
}

export const drawings: Readonly<Record<Drawing, Shapes>> = {
  logo: {
    ring: fine,
    reach: 58,
    gap: 39,
    stroke: 6.5,
    knob: 14,
    sliders: [
      { place: 0.24, filled: false },
      { place: 0.72, filled: true },
      { place: 0.42, filled: false },
    ],
  },
  icon: {
    ring: bold,
    reach: 50,
    gap: 56,
    stroke: 18,
    knob: 24,
    sliders: [
      { place: 0.7, filled: true },
      { place: 0.3, filled: true },
    ],
  },
};

/** Where a ring goes to fill the box's height, and where its middle lands. */
const place = ({ box, middle }: Ring) => {
  const scale = BOX / box.height;
  const x = (BOX - box.width * scale) / 2 - box.x * scale;
  const y = -box.y * scale;
  return {
    transform: `translate(${round(x)} ${round(y)})scale(${scale.toFixed(4)})`,
    middle: [x + middle[0] * scale, y + middle[1] * scale],
  } as const;
};

/** Height of the bottom track, on which the wordmark's letters stand. */
export const BASELINE = place(fine).middle[1] + drawings.logo.gap;

/** The mark's shapes without their `<svg>` element, to place in a larger drawing. */
export const shapes = (
  drawing: Drawing,
  { green, blue }: Pick<Palette, "green" | "blue">,
): string => {
  const { ring, reach, gap, stroke, knob, sliders } = drawings[drawing];
  const {
    transform,
    middle: [middle, center],
  } = place(ring);
  const [left, right] = [middle - reach, middle + reach];
  const rows = sliders.map(({ place, filled }, index) => ({
    x: left + place * (right - left),
    y: round(center + (index - (sliders.length - 1) / 2) * gap),
    filled,
  }));
  const outlines = ring.paths
    .map(({ outline, d }) =>
      outline === 0
        ? `<path d="${d}"/>`
        : `<path stroke="${green}" stroke-width="${outline}" stroke-miterlimit="10" d="${d}"/>`,
    )
    .join("");
  const tracks = rows
    .map(
      ({ x, y }) =>
        `M${round(left)} ${y}H${round(x - knob)}M${round(x + knob)} ${y}H${round(right)}`,
    )
    .join("");
  const knobs = rows
    .map(({ x, y, filled }) =>
      filled
        ? `<circle cx="${round(x)}" cy="${y}" r="${knob}" fill="${blue}"/>`
        : `<circle cx="${round(x)}" cy="${y}" r="${round(knob - stroke / 2)}" fill="none" stroke="${blue}" stroke-width="${stroke}"/>`,
    )
    .join("");
  return `<g fill="${green}" transform="${transform}">${outlines}</g><path stroke="${green}" stroke-width="${stroke}" stroke-linecap="round" d="${tracks}"/>${knobs}`;
};

/** An SVG document that screen readers announce as marimo-studio. */
export const svg = (width: number, height: number, content: string): string =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${round(width)} ${round(height)}" role="img"><title>marimo-studio</title>${content}</svg>`;

export const mark = (drawing: Drawing, theme: Theme): string =>
  svg(BOX, BOX, shapes(drawing, colors[theme]));

/** The mark as a URL for an image's `src`. */
export const markUrl = (drawing: Drawing, theme: Theme): string =>
  `data:image/svg+xml,${encodeURIComponent(mark(drawing, theme))}`;

/** The icon of a browser tab, which follows the browser's color scheme. */
export const favicon = (): string => {
  const { light, dark } = colors;
  const variables = ({ green, blue }: Palette) => `--g:${green};--b:${blue}`;
  const style = `<style>svg{${variables(light)}}@media(prefers-color-scheme:dark){svg{${variables(dark)}}}</style>`;
  return svg(BOX, BOX, style + shapes("icon", { green: "var(--g)", blue: "var(--b)" }));
};

/**
 * The shapes of the mark as an icon in the style of
 * [Lucide](https://lucide.dev/), for a 24 unit `<svg>` with a stroke of 2 in
 * `currentColor` and no fill.
 */
export const LINE_ICON =
  '<circle cx="12" cy="12" r="10"/><path d="M6.5 9h11M6.5 15h11"/><g fill="currentColor" stroke="none"><circle cx="14.5" cy="9" r="2.5"/><circle cx="9.5" cy="15" r="2.5"/></g>';
