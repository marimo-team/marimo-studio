// @vitest-environment jsdom
import { initWasm, Resvg } from "@resvg/resvg-wasm";
import { readFile } from "node:fs/promises";
import { beforeAll, describe, expect, it } from "vite-plus/test";

import type { Theme } from "../src/Colors.ts";

import { colors } from "../src/Colors.ts";
import { lockupSvg } from "../src/Lockup.ts";
import { favicon, LINE_ICON, mark } from "../src/Mark.ts";

const parse = (svg: string) => new DOMParser().parseFromString(svg, "image/svg+xml");

const themes: ReadonlyArray<Theme> = ["light", "dark"];
const drawings = themes.flatMap((theme) => [
  { name: `logo, ${theme}`, svg: mark("logo", theme), theme, budget: 8000 },
  { name: `icon, ${theme}`, svg: mark("icon", theme), theme, budget: 6000 },
  { name: `horizontal, ${theme}`, svg: lockupSvg("horizontal", theme), theme, budget: 16_000 },
  { name: `stacked, ${theme}`, svg: lockupSvg("stacked", theme), theme, budget: 16_000 },
]);

beforeAll(async () => {
  await initWasm(await readFile(new URL(import.meta.resolve("@resvg/resvg-wasm/index_bg.wasm"))));
});

describe.each(drawings)("$name", ({ svg, theme, budget }) => {
  it("is a named SVG whose text is outlined", () => {
    const document = parse(svg);
    expect(document.querySelector("parsererror")).toBeNull();
    expect(document.querySelector("svg > title")?.textContent).toBe("marimo-studio");
    expect(document.querySelector("text, image, metadata")).toBeNull();
  });

  it("uses only its theme's green and blue", () => {
    const used = new Set(svg.match(/#[\da-f]{3,8}\b/gi));
    expect([...used].sort()).toEqual([colors[theme].green, colors[theme].blue].sort());
  });

  it("keeps its ink inside the box and close to every edge", () => {
    const [, , width, height] = (parse(svg).documentElement.getAttribute("viewBox") ?? "")
      .split(" ")
      .map(Number);
    const ink = new Resvg(svg).getBBox();
    if (ink === undefined) {
      throw new Error("The drawing is empty");
    }
    const margins = [ink.x, ink.y, width - ink.x - ink.width, height - ink.y - ink.height];
    expect(Math.min(...margins)).toBeGreaterThanOrEqual(-0.1);
    expect(Math.max(...margins)).toBeLessThan(height * 0.04);
  });

  it("stays within its size budget", () => {
    expect(svg.length).toBeLessThan(budget);
  });
});

const luminance = (hex: string): number => {
  const [red, green, blue] = [1, 3, 5].map((start) => {
    const channel = Number.parseInt(hex.slice(start, start + 2), 16) / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
};
const contrast = (one: string, other: string): number => {
  const [dark, light] = [luminance(one), luminance(other)].sort((a, b) => a - b);
  return (light + 0.05) / (dark + 0.05);
};

it.each(themes)("reads as text on the %s background", (theme) => {
  const { background, green, blue, text, muted } = colors[theme];
  for (const color of [green, blue, text, muted]) {
    expect(contrast(color, background)).toBeGreaterThanOrEqual(4.5);
  }
});

it("gives the tab icon both color schemes", () => {
  const document = parse(favicon());
  expect(document.querySelector("parsererror")).toBeNull();
  const style = document.querySelector("style")?.textContent ?? "";
  const [light, dark] = style.split("@media(prefers-color-scheme:dark)");
  expect(light).toContain(colors.light.green);
  expect(dark).toContain(colors.dark.green);
});

it("draws the line icon in the current color alone", () => {
  const icon = `<svg xmlns="http://www.w3.org/2000/svg">${LINE_ICON}</svg>`;
  expect(parse(icon).querySelector("parsererror")).toBeNull();
  expect(icon).not.toMatch(/#[\da-f]{3}/i);
});
