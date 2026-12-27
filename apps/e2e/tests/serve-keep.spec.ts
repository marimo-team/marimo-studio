import { servingCases } from "./serve-cases.ts";
import { test } from "./served.ts";

// The proxy keeps `/occupancy` and `Host`, and serve runs with `--base-url`.
test.use({ mode: "keep" });

servingCases();
