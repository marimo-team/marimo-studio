/** The image a link to the documentation shows in chats and feeds. @module */
import { readFileSync } from "node:fs";

import { colors } from "./Colors.ts";
import { lockup } from "./Lockup.ts";
import { outline } from "./Text.ts";

export const SOCIAL = { width: 1200, height: 630, scale: 2 } as const;

const HEADLINE = "Custom views for marimo notebooks";
const SUPPORT = "Build pages, slides, and reports from your notebook’s outputs and variables.";

const MARGIN = 72;
const GUTTER = 32;
const COLUMN = (SOCIAL.width - 2 * MARGIN - GUTTER) / 2;
const PANEL_TOP = 302;
const PICTURE_HEIGHT = 330;
const LOGO_HEIGHT = 58;
const { text, muted } = colors.light;

/** One line of text whose ink spans the image between its margins. */
const line = (content: string, baseline: number, weight: "regular" | "bold", fill: string) => {
  const sample = outline(content, 0, 0, { weight, size: 100 });
  const size = ((SOCIAL.width - 2 * MARGIN) / (sample.right - sample.left)) * 100;
  const { path } = outline(content, MARGIN - (sample.left * size) / 100, baseline, {
    weight,
    size,
  });
  return `<path fill="${fill}" d="${path}"/>`;
};

/** A picture in a rounded panel that runs off the bottom of the image. */
const panel = (name: "notebook" | "page", x: number): string => {
  const file = readFileSync(new URL(`../pictures/${name}.png`, import.meta.url));
  const box = `x="${x}" y="${PANEL_TOP}" width="${COLUMN}" rx="12"`;
  const picture = `<image x="${x}" y="${PANEL_TOP}" width="${COLUMN}" height="${PICTURE_HEIGHT}" href="data:image/png;base64,${file.toString("base64")}" clip-path="url(#${name})"/>`;
  return `<clipPath id="${name}"><rect ${box} height="400"/></clipPath>${picture}<rect ${box} height="400" fill="none" stroke="#cfd5cc" stroke-width="1.5"/>`;
};

/** The social image as an SVG, with its text outlined and its pictures inlined. */
export const socialSvg = (): string => {
  const { width, height } = SOCIAL;
  const logo = lockup("horizontal", "light");
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}">` +
    `<rect width="${width}" height="${height}" fill="#f4f5f1"/>` +
    `<g transform="translate(${MARGIN} 50)scale(${LOGO_HEIGHT / logo.height})">${logo.content}</g>` +
    line(HEADLINE, 190, "bold", text) +
    line(SUPPORT, 248, "regular", muted) +
    panel("notebook", MARGIN) +
    panel("page", MARGIN + COLUMN + GUTTER) +
    "</svg>"
  );
};
