import * as Problems from "@marimo-team/host-protocol/Problems";
import { HttpClientError, HttpClientRequest, HttpClientResponse } from "effect/http";
import { expect, test } from "vite-plus/test";

import { describe } from "../src/errors.ts";

const request = HttpClientRequest.get("http://studio.test/api/views/report/documents/view.toml");

test("a failed connection reads as an unreachable server", () => {
  const error = new HttpClientError.HttpClientError({
    reason: new HttpClientError.TransportError({ request }),
  });
  expect(describe(error)).toBe("Studio could not reach its server.");
});

test("an answer the page cannot read names its status", () => {
  const response = HttpClientResponse.fromWeb(request, new Response(null, { status: 409 }));
  const error = new HttpClientError.HttpClientError({
    reason: new HttpClientError.StatusCodeError({ request, response }),
  });
  expect(describe(error)).toBe(
    "Studio's server answered with HTTP 409, which this page could not read.",
  );
});

test("a problem reads as its detail", () => {
  expect(
    describe(Problems.NotFoundProblem.make({ detail: "View 'report' has no project folder." })),
  ).toBe("View 'report' has no project folder.");
});
