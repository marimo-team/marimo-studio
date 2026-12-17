import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { describe, expect, test } from "vite-plus/test";

import { pageDeclarations } from "../page-types.ts";

const api = fileURLToPath(new URL("../../../packages/presentation/src/api.ts", import.meta.url));

describe("pageDeclarations", () => {
  test("declares the page API without importing Effect or any other module", async () => {
    const declarations = pageDeclarations(await readFile(api, "utf8"), api);

    expect(declarations).toContain(
      "export declare function connect(options?: RequestOptions): Promise<Notebook>;",
    );
    expect(declarations).toContain("export declare class StudioError extends Error");
    expect(declarations).not.toMatch(/\bimport\b/);
    expect(declarations).not.toContain("effect");
  });

  test("rejects a module whose declarations would import another module", () => {
    const source =
      'import type { Effect } from "effect";\nexport const run = (effect: Effect.Effect<void>): Effect.Effect<void> => effect;\n';

    expect(() => pageDeclarations(source, "page.ts")).toThrow("must not import");
  });
});
