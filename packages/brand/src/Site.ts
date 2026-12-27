/** The brand files the documentation site publishes, by their path on the site. @module */
import { initWasm, Resvg } from "@resvg/resvg-wasm";
import { readFile } from "node:fs/promises";

import type { Theme } from "./Colors.ts";
import type { Layout } from "./Lockup.ts";

import { lockupSvg } from "./Lockup.ts";
import { favicon, mark } from "./Mark.ts";
import { SOCIAL, socialSvg } from "./Social.ts";

const themes: ReadonlyArray<Theme> = ["light", "dark"];
const layouts: ReadonlyArray<Layout> = ["horizontal", "stacked"];

let wasm: Promise<void> | undefined;

/** Draw an SVG as a PNG. The renderer is WebAssembly, so every platform writes the same bytes. */
const png = async (svg: string, width: number): Promise<Uint8Array> => {
  wasm ??= readFile(new URL(import.meta.resolve("@resvg/resvg-wasm/index_bg.wasm"))).then(initWasm);
  await wasm;
  return new Resvg(svg, { fitTo: { mode: "width", value: width } }).render().asPng();
};

/** Every published file. Read the names from here when checking a build. */
export const siteFiles = async (): Promise<ReadonlyMap<string, string | Uint8Array>> => {
  const files = new Map<string, string | Uint8Array>([
    ["favicon.svg", favicon()],
    ["og.png", await png(socialSvg(), SOCIAL.width * SOCIAL.scale)],
  ]);
  for (const theme of themes) {
    const drawings: ReadonlyArray<readonly [name: string, svg: string, width: number]> = [
      ["mark", mark("logo", theme), 1024],
      ...layouts.map(
        (layout) =>
          [
            `lockup-${layout}`,
            lockupSvg(layout, theme),
            layout === "stacked" ? 1200 : 2000,
          ] as const,
      ),
    ];
    for (const [name, svg, width] of drawings) {
      files.set(`brand/marimo-studio-${name}-${theme}.svg`, svg);
      files.set(`brand/marimo-studio-${name}-${theme}.png`, await png(svg, width));
    }
  }
  return files;
};
