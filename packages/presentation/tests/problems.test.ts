import * as Problems from "@marimo-team/host-protocol/Problems";
import { Cause } from "effect";
import { expect, test } from "vite-plus/test";

import { describe } from "../src/problems.ts";

test("an ended session reads in the server's own words, which say how to come back", () => {
  const detail = "Your sign-in to marimo ended. Reload marimo's editor to sign in again.";

  expect(describe(Cause.fail(Problems.UnauthorizedProblem.make({ detail })))).toEqual({
    code: "unauthorized",
    message: detail,
    hint: undefined,
  });
});
