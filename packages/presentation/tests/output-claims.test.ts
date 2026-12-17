import { expect, test } from "vite-plus/test";

import { Claims } from "../src/outputs/Claims.ts";

test("the first host owns a name until it releases it, then the next one does", () => {
  const claims = new Claims();
  const first = document.createElement("marimo-output");
  const second = document.createElement("marimo-output");
  const changes: Array<string> = [];
  claims.subscribe(() => changes.push("changed"));

  const releaseFirst = claims.claim("summary", first);
  claims.claim("summary", second);
  expect(claims.owner("summary")).toBe(first);

  releaseFirst();
  releaseFirst();
  expect(claims.owner("summary")).toBe(second);
  expect(changes).toEqual(["changed"]);
});
