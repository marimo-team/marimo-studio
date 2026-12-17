/** The marimo release that tests and the documentation run. @module */
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { root } from "./Repository.ts";

/**
 * The release that `MARIMO_VERSION` names, or the one the browser build uses,
 * which the catalog in `pnpm-workspace.yaml` names.
 */
export const marimoVersion = (): string => {
  const catalog = readFileSync(join(root, "pnpm-workspace.yaml"), "utf8");
  const version =
    process.env["MARIMO_VERSION"] || /"@marimo-team\/frontend": (\S+)/.exec(catalog)?.[1];
  if (version === undefined) {
    throw new Error("The catalog in pnpm-workspace.yaml names no @marimo-team/frontend.");
  }
  return version;
};
