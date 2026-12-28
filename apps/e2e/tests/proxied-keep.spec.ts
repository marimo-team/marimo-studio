import { proxiedCases } from "./proxied-cases.ts";
import { test } from "./proxied.ts";

// marimo runs with `--base-url /notebooks/a1b2c3`, and a page on another
// origin frames the editor.
test.use({ mode: "keep" });

proxiedCases(true);
