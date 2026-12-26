import { spawnSync } from "node:child_process";
import { glob, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, test } from "vite-plus/test";
import { parseSync } from "vite/rolldown/experimental";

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

type Program = ReturnType<typeof parseSync>["program"];

/** The functions and types a page API file exports. */
const exported = (body: Program["body"]) => {
  const names: Array<{ readonly kind: "type" | "value"; readonly name: string }> = [];
  for (const statement of body) {
    const node = statement.type === "ExportNamedDeclaration" ? statement.declaration : null;
    if (node?.type === "TSInterfaceDeclaration" || node?.type === "TSTypeAliasDeclaration") {
      names.push({ kind: "type", name: node.id.name });
    } else if (node?.type === "TSDeclareFunction" && node.id !== null) {
      names.push({ kind: "value", name: node.id.name });
    }
  }
  return names;
};

/** `file`'s `declare module "marimo-studio"`, as the text and statements of a module. */
const declaredModule = (file: string, text: string) => {
  const [module] = parseSync(file, text).program.body;
  if (module?.type !== "TSModuleDeclaration" || module.body?.type !== "TSModuleBlock") {
    throw new Error(`${file} declares no module.`);
  }
  const { start, end, body } = module.body;
  return { text: text.slice(start + 1, end - 1), body };
};

/**
 * What the compiler says when page code that trusts `files` meets the real
 * API: each file's declarations must accept the API's own values, and what
 * they let a page pass must be something the API takes.
 */
const mistakes = async (files: ReadonlyArray<readonly [name: string, text: string]>) => {
  const directory = await mkdtemp(join(tmpdir(), "page-api-"));
  try {
    await writeFile(
      join(directory, "api.d.ts"),
      pageDeclarations(await readFile(api, "utf8"), api),
    );
    const checks = await Promise.all(
      files.map(async ([file, source], index) => {
        const { text, body } = declaredModule(file, source);
        // Two `unique symbol` declarations are two types, so a file that
        // declares one takes the API's.
        const shared = text.replaceAll(
          /export const (\w+): unique symbol;/g,
          'import { $1 } from "./api";\nexport { $1 };',
        );
        await writeFile(join(directory, `declared-${index}.d.ts`), shared);
        const names = exported(body).map(({ kind, name }) => {
          const type = (from: string) =>
            kind === "value"
              ? `typeof ${from}.${name}`
              : `${from}.${name}${name === "MarimoTable" ? "<Row>" : ""}`;
          return `export const ${name}: ${type("declared")} = {} as ${type("api")};`;
        });
        const check = [
          `// ${file}`,
          'import type * as api from "./api";',
          `import type * as declared from "./declared-${index}";`,
          "interface Row { readonly id: string }",
          'type Options<N extends { follow: any }> = Parameters<N["follow"]>[2];',
          ...names,
          "export const options: Options<api.Notebook> = {} as Options<declared.Notebook>;",
          'export const status: api.ValueState["status"] = {} as declared.ValueState["status"];',
        ];
        await writeFile(join(directory, `check-${index}.ts`), check.join("\n"));
        return `check-${index}.ts`;
      }),
    );
    const compiler = createRequire(import.meta.url).resolve("typescript/package.json");
    const flags = ["--noEmit", "--strict", "--pretty", "false", "--types", ""];
    const target = ["--target", "es2023", "--lib", "es2023,dom,dom.iterable", "--module", "esnext"];
    const { stdout } = spawnSync(
      process.execPath,
      [join(dirname(compiler), "bin/tsc"), ...flags, ...target, ...checks],
      { cwd: directory, encoding: "utf8" },
    );
    return stdout;
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
};

const root = fileURLToPath(new URL("../../..", import.meta.url));
const shared = "packages/marimo-studio/src/marimo_studio/_providers/builtin/_deno/page-api.d.ts";

describe("the page API a view project declares", () => {
  test("is true of the page API", async () => {
    const examples = await Array.fromAsync(
      glob("examples/studio/*/*/src/page-api.d.ts", { cwd: root }),
    );
    const files = await Promise.all(
      [shared, ...examples].map(
        async (file) => [file, await readFile(join(root, file), "utf8")] as const,
      ),
    );

    expect(examples.length).toBeGreaterThan(0);
    expect(await mistakes(files)).toBe("");
  });

  test.each([
    ["a member the API lacks", "readonly numRows: number;", "readonly rowCount: number;"],
    ["a type the API does not return", "readonly numRows: number;", "readonly numRows: string;"],
    ["a state the API never reports", '| "updating"', '| "updating" | "stale"'],
    ["a state left out", '| "updating"', ""],
    ["an option the API does not take", "signal?: AbortSignal", "signal?: number"],
    ["a type that does not exist", "toArray(): Array<Row>;", "toArray(): Rows;"],
  ])("fails for %s", async (_case, stated, wrong) => {
    const text = await readFile(join(root, shared), "utf8");
    expect(text).toContain(stated);

    expect(await mistakes([[shared, text.replace(stated, wrong)]])).toContain("error TS");
  });
});
