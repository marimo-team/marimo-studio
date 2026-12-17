/**
 * The repository root. Scripts resolve repository paths against it, and
 * `Process` runs commands in it, so a script works from any directory.
 *
 * @module
 */
import { join } from "node:path";

export const root = join(import.meta.dirname, "..", "..");
