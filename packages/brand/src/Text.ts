/** Text set in PT Sans and drawn as outlines, so no font is needed to show it. @module */
import { readFileSync } from "node:fs";
// Node.js loads the CommonJS build, which exports everything on its default.
// oxlint-disable-next-line import/default
import opentype from "opentype.js";

import { round } from "./Round.ts";

const font = (weight: 400 | 700) => {
  const file = `@fontsource/pt-sans/files/pt-sans-latin-${weight}-normal.woff`;
  const bytes = readFileSync(new URL(import.meta.resolve(file)));
  return opentype.parse(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength));
};
const fonts = { regular: font(400), bold: font(700) };

export interface Style {
  readonly weight: keyof typeof fonts;
  readonly size: number;
  /** Space added after a pair of letters, in thousandths of the size, beside the font's own. */
  readonly kerning?: Readonly<Record<string, number>>;
}

export interface Outline {
  readonly path: string;
  /** Edges of the ink. */
  readonly left: number;
  readonly right: number;
  /** Where the next letter would start. */
  readonly end: number;
}

/** Height of a lowercase x, as a fraction of the size. */
export const X_HEIGHT = 0.5;

/** Outline one line of `text` that starts at `x` on the baseline `y`. */
export const outline = (text: string, x: number, y: number, style: Style): Outline => {
  const face = fonts[style.weight];
  const scale = style.size / face.unitsPerEm;
  const glyphs = face.stringToGlyphs(text);
  let end = x;
  let path = "";
  let left = Number.POSITIVE_INFINITY;
  let right = Number.NEGATIVE_INFINITY;
  for (const [index, glyph] of glyphs.entries()) {
    const box = glyph.getBoundingBox();
    if (glyph.path.commands.length > 0) {
      left = Math.min(left, end + box.x1 * scale);
      right = Math.max(right, end + box.x2 * scale);
    }
    for (const command of glyph.getPath(end, y, style.size).commands) {
      const points =
        command.type === "Z"
          ? []
          : [
              ...(command.type === "C" ? [command.x1, command.y1, command.x2, command.y2] : []),
              ...(command.type === "Q" ? [command.x1, command.y1] : []),
              command.x,
              command.y,
            ];
      path += command.type + points.map(round).join(" ");
    }
    const next = glyphs[index + 1];
    end += (glyph.advanceWidth ?? 0) * scale;
    if (next !== undefined) {
      end += face.getKerningValue(glyph, next) * scale;
      end += ((style.kerning?.[text.slice(index, index + 2)] ?? 0) * style.size) / 1000;
    }
  }
  return { path, left, right, end };
};
