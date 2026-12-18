import { proxiedCases } from "./proxied-cases.ts";
import { test } from "./proxied.ts";

// The proxy removes `/notebooks/a1b2c3`, and the browser opens the editor itself.
test.use({ mode: "strip" });

proxiedCases(false);
