import { Buffer } from "node:buffer";
import { beforeAll, expect, it } from "vite-plus/test";

import { siteFiles } from "../src/Site.ts";

const lockups = ["horizontal", "stacked"].flatMap((layout) =>
  ["light", "dark"].map((theme) => `brand/marimo-studio-lockup-${layout}-${theme}`),
);
const marks = ["light", "dark"].map((theme) => `brand/marimo-studio-mark-${theme}`);
const published = [...lockups, ...marks].flatMap((name) => [`${name}.svg`, `${name}.png`]);

const pngSize = (content: string | Uint8Array | undefined) => {
  const bytes = Buffer.from(content ?? "");
  return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
};

let files: Awaited<ReturnType<typeof siteFiles>>;

// Drawing every file takes a shared CI runner past the default timeout.
beforeAll(async () => {
  files = await siteFiles();
}, 60_000);

it("writes every published name", () => {
  expect([...files.keys()].sort()).toEqual(["favicon.svg", "og.png", ...published].sort());
  expect(pngSize(files.get("brand/marimo-studio-mark-light.png"))).toEqual({
    width: 1024,
    height: 1024,
  });
});

it("draws the social image at twice 1200 by 630 within its budget", () => {
  const image = files.get("og.png");
  expect(pngSize(image)).toEqual({ width: 2400, height: 1260 });
  expect(image?.length).toBeLessThan(500_000);
});
