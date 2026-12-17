import { expect, test } from "vite-plus/test";

import { Claims } from "../src/cells/Claims.ts";

test("the first host owns a name until it releases it, then the next one does", () => {
  const claims = new Claims();
  const first = document.createElement("marimo-cell");
  const second = document.createElement("marimo-cell");
  const changes: Array<string> = [];
  claims.subscribe(() => changes.push("changed"));

  const releaseFirst = claims.claim("summary", first);
  claims.claim("summary", second);
  expect([claims.owns("summary", first), claims.owns("summary", second)]).toEqual([true, false]);

  releaseFirst();
  releaseFirst();
  expect(claims.owns("summary", second)).toBe(true);
  expect(changes).toEqual(["changed"]);
});
