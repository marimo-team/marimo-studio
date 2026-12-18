import { describe, expect, test } from "vite-plus/test";

import { model } from "./model.ts";

const { verify, reach } = await model("Grants");

describe("a page's grant while an agent edits view.toml", () => {
  test("holds no capability view.toml withholds once a build settles", async () => {
    const result = await verify();

    expect(result).toMatchObject({ status: "success", queuedStates: 0 });
  });

  // Each scenario is a state the page reaches. The checker reports its
  // negation as violated, with the path that reaches it.
  test("narrows after a failed build that revokes a capability", async () => {
    const trace = await reach(
      String.raw`settled /\ ~builds /\ readable /\ limited /\ Effective # {}`,
    );

    expect(trace.map((step) => step.action)).toEqual(expect.arrayContaining(["Write", "Build"]));
  });

  test("keeps only its streams after a build over an unreadable view.toml", async () => {
    const trace = await reach(String.raw`settled /\ ~readable /\ Effective = {}`);

    expect(trace.at(-1)?.action).toBe("Build");
  });

  test("reopens its stream under the grant a failed build narrowed", async () => {
    const trace = await reach(
      String.raw`settled /\ limited /\ Effective # published /\ streams = {Effective}`,
    );
    const actions = trace.map((step) => step.action);

    expect(actions.lastIndexOf("Open")).toBeGreaterThan(actions.lastIndexOf("Build"));
  });

  test.each([
    ["keepPublished", "GrantWithinDisk"],
    ["unreadableKeeps", "GrantWithinDisk"],
    ["silentFeed", "StreamsWithinDisk"],
  ])("%s violates %s", async (mutation, invariant) => {
    const result = await verify({ Mutation: mutation });

    expect(result).toMatchObject({
      status: "invariant-violation",
      violation: { name: invariant },
    });
    expect(result.violation?.trace.at(-1)?.action).toBe("Build");
  });
});
