import type { Plugin } from "vite";

import { readFile } from "node:fs/promises";
import { isolatedDeclarationSync, parseSync } from "vite/rolldown/experimental";

/**
 * Return the declarations of the page API module at `source`, a module whose
 * exports carry explicit types. Throws when they do not, or when the result
 * would import anything, since page code reads it without Studio's sources.
 */
export const pageDeclarations = (text: string, fileName: string): string => {
  const result = isolatedDeclarationSync(fileName, text);
  if (result.errors.length > 0) {
    const problems = result.errors.map((error) => error.message).join("\n");
    throw new Error(`${fileName} needs explicit types on its exports:\n${problems}`);
  }
  const imports = parseSync("declarations.d.ts", result.code).program.body.filter(
    (statement) =>
      statement.type === "ImportDeclaration" ||
      statement.type === "TSImportEqualsDeclaration" ||
      ((statement.type === "ExportNamedDeclaration" || statement.type === "ExportAllDeclaration") &&
        statement.source !== null),
  );
  if (imports.length > 0 || result.code.includes("import(")) {
    throw new Error(`The declarations of ${fileName} must not import other modules.`);
  }
  return result.code;
};

/** Emit the declarations of the page API module at `source` as `fileName`. */
export const pageTypes = ({ source, fileName }: { source: string; fileName: string }): Plugin => ({
  name: "marimo-studio-page-types",
  apply: "build",
  async generateBundle() {
    this.addWatchFile(source);
    this.emitFile({
      type: "asset",
      fileName,
      source: pageDeclarations(await readFile(source, "utf8"), source),
    });
  },
});
