import { assert, describe, expect, test } from "vite-plus/test";

import type { Receipt } from "../../packages/outputs/src/internal/WidgetUpdates.ts";

import { WidgetUpdates } from "../../packages/outputs/src/internal/WidgetUpdates.ts";
import { model } from "./model.ts";

const { verify, reach } = await model("Controls");

type Trace = Awaited<ReturnType<typeof reach>>;
type Notifications = ReturnType<WidgetUpdates["visible"]>;
type WidgetState = Parameters<WidgetUpdates["sync"]>[0];
type Plain = number | string | boolean | ReadonlyArray<Plain> | { readonly [key: string]: Plain };

const CONTROL = "Xref-0";

// The runtime id stays opaque to `WidgetUpdates`, so any one id stands for the runtime.
const isRuntimeId = (id: string): id is WidgetState["runtime_id"] => id.length > 0;
const runtimeId = (id: string): WidgetState["runtime_id"] => {
  if (!isRuntimeId(id)) {
    throw new Error("A runtime id is a non-empty string.");
  }
  return id;
};
const RUNTIME = runtimeId("rt-1");

type Table = { readonly [key: string]: Plain };
const isTable = (value: Plain | undefined): value is Table =>
  typeof value === "object" && !Array.isArray(value);
const isList = (value: Plain | undefined): value is ReadonlyArray<Plain> => Array.isArray(value);

type Json = Notifications[number];
type JsonObject = { readonly [key: string]: Json };
const isJsonObject = (value: Json | undefined): value is JsonObject =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** A checker value as plain data: a tuple as an array, any other function as an object. */
const plain = (value: unknown): Plain => {
  if (typeof value === "number" || typeof value === "string" || typeof value === "boolean") {
    return value;
  }
  if (
    typeof value !== "object" ||
    value === null ||
    !("kind" in value) ||
    value.kind !== "Function" ||
    !("domain" in value && Array.isArray(value.domain)) ||
    !("range" in value && Array.isArray(value.range))
  ) {
    throw new Error(`Unexpected checker value ${JSON.stringify(value)}`);
  }
  const range: ReadonlyArray<unknown> = value.range;
  if ("functionClass" in value && value.functionClass === "tuple") {
    return range.map(plain);
  }
  const domain: ReadonlyArray<unknown> = value.domain;
  return Object.fromEntries(domain.map((key, index) => [String(key), plain(range[index])]));
};

/** One state of a checker trace, read by variable and page. */
class Snapshot {
  readonly #variables: { readonly [name: string]: Plain };

  constructor(state: Trace[number]["state"]) {
    this.#variables = Object.fromEntries(
      Object.entries(state).map(([name, value]) => [name, plain(value)]),
    );
  }

  get pages(): ReadonlyArray<string> {
    const shown = this.#variables.shown;
    return isTable(shown) ? Object.keys(shown) : [];
  }

  #at(name: string, page?: string): Plain | undefined {
    const value = this.#variables[name];
    if (page === undefined) {
      return value;
    }
    return isTable(value) ? value[page] : undefined;
  }

  number(name: string, page?: string): number {
    const value = this.#at(name, page);
    if (typeof value !== "number") {
      throw new Error(`${name} ${page ?? ""} is not a number`);
    }
    return value;
  }

  numbers(name: string, page: string): ReadonlyArray<number> {
    const value = this.#at(name, page);
    if (!isList(value)) {
      throw new Error(`${name} ${page} is not a sequence`);
    }
    return value.filter((item): item is number => typeof item === "number");
  }
}

/** One page's control, driven through the `WidgetUpdates` it renders from. */
class Page {
  readonly updates = new WidgetUpdates();
  readonly receipts: Array<Receipt> = [];
  shown: unknown;

  constructor() {
    this.read(0);
  }

  show(notifications: Notifications) {
    for (const notification of notifications) {
      if (isJsonObject(notification) && notification.ui_element === CONTROL) {
        const message = notification.message;
        if (isJsonObject(message)) {
          this.shown = message.value;
        }
      }
    }
  }

  read(value: number) {
    const state: WidgetState = {
      runtime_id: RUNTIME,
      values: { [CONTROL]: value },
      models: [],
    };
    this.show(this.updates.sync(state));
  }
}

/**
 * Drive each page's `WidgetUpdates` through a path the checker found, and
 * check the value each page's control shows after every step.
 */
function replay(trace: Trace) {
  const states = trace.map((step) => new Snapshot(step.state));
  const first = states[0];
  assert.isDefined(first);
  const pages = new Map(first.pages.map((name) => [name, new Page()]));
  let before = first;
  for (const [index, { action }] of trace.entries()) {
    const state = states[index];
    assert.isDefined(state);
    const changed = (pick: (snapshot: Snapshot, name: string) => number) =>
      [...pages.keys()].find((name) => pick(state, name) !== pick(before, name));
    switch (action) {
      case "Set": {
        const name = changed((snapshot, page) => snapshot.number("sets", page));
        const page = name === undefined ? undefined : pages.get(name);
        assert.isDefined(name);
        assert.isDefined(page);
        const value = state.number("last", name);
        const receipt = page.updates.begin(
          { kind: "set_values", values: { [CONTROL]: value } },
          `${name}-${state.number("sets", name)}`,
        );
        assert.isNotNull(receipt);
        page.receipts.push(receipt);
        page.shown = value;
        break;
      }
      case "Answer": {
        const name = changed((snapshot, page) => snapshot.number("answers", page));
        assert.isDefined(name);
        const page = pages.get(name);
        const receipt = page?.receipts[state.number("answers", name) - 1];
        assert.isDefined(receipt);
        page?.show(receipt.answer());
        break;
      }
      case "Read": {
        const name = [...pages.keys()].find(
          (page) => state.numbers("reads", page).length < before.numbers("reads", page).length,
        );
        assert.isDefined(name);
        const value = before.numbers("reads", name)[0];
        assert.isDefined(value);
        pages.get(name)?.read(value);
        break;
      }
      case "Expire": {
        const name = changed((snapshot, page) => snapshot.numbers("edits", page).length);
        assert.isDefined(name);
        const receipt = pages.get(name)?.receipts.at(-1);
        assert.isDefined(receipt);
        pages.get(name)?.show(receipt.expire());
        break;
      }
      case undefined:
      case "Accept":
      case "Apply":
      case "Refresh":
        break;
      default:
        throw new Error(`Unexpected controls action ${action}`);
    }
    for (const [name, page] of pages) {
      expect(page.shown, `${name} after ${action ?? "Init"}`).toBe(state.number("shown", name));
    }
    before = state;
  }
  return { actions: trace.map((step) => step.action), last: before, pages };
}

// The checker explores millions of states for this model, which takes a
// shared CI runner tens of seconds.
const CHECK_TIMEOUT = 120_000;

describe("pages setting one control", () => {
  test(
    "show the runtime's value once settled",
    async () => {
      const result = await verify();

      expect(result).toMatchObject({ status: "success", queuedStates: 0 });
    },
    CHECK_TIMEOUT,
  );

  test(
    "a page whose value lost shows the winner's once the host answers it",
    async () => {
      const { actions, last } = replay(
        await reach(
          String.raw`Settled /\ (\A p \in Pages : sets[p] = 1)
          /\ \E p \in Pages : last[p] # kernel /\ shown[p] = kernel`,
        ),
      );

      expect(actions).not.toContain("Expire");
      const kernel = last.number("kernel");
      expect(last.pages.map((page) => last.number("shown", page))).toEqual([kernel, kernel]);
    },
    CHECK_TIMEOUT,
  );

  test(
    "a page shows another page's value that matches its earlier edit once its wait ends",
    async () => {
      const { last, pages } = replay(
        await reach(
          String.raw`Settled /\ \E p \in Pages :
          /\ Len(edits[p]) = 2 /\ edits[p][1] = kernel /\ last[p] # kernel
          /\ \E q \in Pages \ {p} : sets[q] = 1 /\ last[q] = kernel`,
        ),
      );
      const [name, held] =
        [...pages].find(([page]) => last.numbers("edits", page).length === 2) ?? [];
      assert.isDefined(name);
      assert.isDefined(held);
      expect(held.shown).toBe(last.number("last", name));

      const newest = held.receipts.at(-1);
      assert.isDefined(newest);
      held.show(newest.expire());

      expect(held.shown).toBe(last.number("kernel"));
    },
    CHECK_TIMEOUT,
  );
});

describe("a page that breaks the rule", () => {
  test.each([
    ["holdForeign", "Prompt", "holds another page's value until its wait ends"],
    ["forgetReported", "Converged", "keeps its own value when its wait ends"],
    ["foreignBaseline", "OwnValueStays", "takes a late read of its earlier value for a new one"],
  ])(
    "%s violates %s: it %s",
    async (mutation, invariant) => {
      const result = await verify({ Mutation: mutation });

      expect(result).toMatchObject({
        status: "invariant-violation",
        violation: { name: invariant },
      });
    },
    CHECK_TIMEOUT,
  );
});
