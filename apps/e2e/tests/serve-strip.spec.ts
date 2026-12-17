import { servingCases } from "./serve-cases.ts";
import { test } from "./served.ts";

// The proxy removes `/occupancy` and rewrites `Host` to the listening address.
test.use({ mode: "strip" });

servingCases();
