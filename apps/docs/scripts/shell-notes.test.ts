import { expect, it } from "vite-plus/test";
import { createMarkdownRenderer } from "vitepress";

import { shellNotes } from "../.vitepress/shell-notes.ts";

const renderer = createMarkdownRenderer(process.cwd(), { codeTransformers: [shellNotes] });

it("pairs shell notes with their arguments and keeps the copied command runnable", async () => {
  const md = await renderer;
  const command = "marimo-studio export analysis.py \\\n  report \\\n  --output public";
  const html = await md.renderAsync(
    ["```sh", "# --output  Folder to publish", "# report    View name", "", command, "```"].join(
      "\n",
    ),
  );

  const code = /<code\b[^>]*>([\s\S]*?)<\/code>/.exec(html)?.[1] ?? "";
  const text = (markup: string) => markup.replaceAll(/<[^>]*>/g, "");
  expect(text(code).split("\n")).toEqual([
    "marimo-studio export analysis.py \\",
    expect.stringMatching(/report.*# View name/),
    expect.stringMatching(/--output public.*# Folder to publish/),
  ]);

  // VitePress excludes elements marked vp-copy-ignore when copying a code block.
  const copied = code.replaceAll(/<span class="[^"]*vp-copy-ignore[^"]*">[^<]*<\/span>/g, "");
  expect(text(copied)).toBe(command);
});

it("reports an unmatched shell note", async () => {
  const md = await renderer;
  const block = ["```sh", "# --port  Port to use", "", "marimo-studio serve", "```"];
  await expect(md.renderAsync(block.join("\n"))).rejects.toThrow("--port");
});
