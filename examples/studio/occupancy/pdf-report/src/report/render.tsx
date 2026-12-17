import initPdf, { render } from "takumi-pdf/no-init";

import { OccupancyReport } from "./OccupancyReport.tsx";
import type { OccupancyAnalysis } from "./types.ts";

// Takumi's renderer is a WebAssembly module. The view loads the published
// build from jsDelivr and checks it against this digest.
const TAKUMI_WASM = "https://cdn.jsdelivr.net/npm/takumi-pdf@0.11.0/pkg/takumi_pdf_wasm_bg.wasm";
const TAKUMI_WASM_INTEGRITY = "sha384-okz9r1n/F+k/358kBqCQfT7J96Z+drP3zt54tICcXUCT/Ki6ccESa5aOCqVDCvVx";

const fonts = [
  ["Newsreader", "Regular"],
  ["Inter", "Regular"],
  ["Inter", "Medium"],
  ["Inter", "SemiBold"],
  ["Inter", "Bold"],
];

let ready: Promise<{ name: string; data: ArrayBuffer }[]> | undefined;

const prepare = () => {
  ready ??= (async () => {
    await initPdf({ module_or_path: fetch(TAKUMI_WASM, { integrity: TAKUMI_WASM_INTEGRITY }) });
    return Promise.all(fonts.map(async ([name, weight]) => {
      const response = await fetch(new URL(`./fonts/${name}-${weight}.ttf`, document.baseURI).href);
      if (!response.ok) throw new Error(`${name} ${weight} is unavailable (${response.status})`);
      return { name, data: await response.arrayBuffer() };
    }));
  })().catch((error: unknown) => {
    // Let the next render retry a failed download.
    ready = undefined;
    throw error;
  });
  return ready;
};

/** Render the three-page report for one `occupancy_analysis` snapshot. */
export const renderReport = async (analysis: OccupancyAnalysis): Promise<Blob> => {
  const fonts = await prepare();
  const pdf = await render(<OccupancyReport analysis={analysis} />, { fonts, margin: 0, size: "a4" });
  return new Blob([pdf.slice()], { type: "application/pdf" });
};
