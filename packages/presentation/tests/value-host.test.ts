import * as ProtocolValues from "@marimo-studio/protocol/experimental/Values";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { afterEach, beforeEach, describe, expect, test, vi } from "vite-plus/test";

import type { Lease } from "../src/Connection.ts";

import { Readiness } from "../src/Readiness.ts";
import * as Values from "../src/values/Host.ts";
import {
  completed,
  edited,
  execution,
  fakeConnection,
  fakeHost,
  reading,
  run,
  snapshot,
  variable,
} from "./fake-notebook.ts";

const connection = fakeConnection();
const readiness = new Readiness(document.documentElement);

let lease: Lease;
let host: ReturnType<typeof fakeHost>;
let stop: () => void;

beforeEach(() => {
  lease = connection.hold();
  host = fakeHost(lease);
  stop = Values.start(document.body, {
    connection,
    readiness,
    declared: new Map([["order-counts", "metrics"]]),
  });
});

afterEach(() => {
  document.body.replaceChildren();
  stop();
  lease.release();
});

type ValueElement = HTMLElement & { readonly marimoValue?: unknown };

const mount = (selector: string): ValueElement => {
  const element = document.createElement("span");
  element.setAttribute("mo-value", selector);
  document.body.append(element);
  return element;
};

const reaches = (element: Element, state: string) =>
  new Promise<void>((resolve) => {
    const check = () => {
      if (element.getAttribute("data-state") === state) {
        observer.disconnect();
        resolve();
      }
    };
    const observer = new MutationObserver(check);
    observer.observe(element, { attributes: true, attributeFilter: ["data-state"] });
    check();
  });

const next = (element: Element, type: string) =>
  new Promise<CustomEvent>((resolve) => {
    element.addEventListener(
      type,
      (event) => {
        if (event instanceof CustomEvent) {
          resolve(event);
        }
      },
      { once: true },
    );
  });

const json = (data: string, update = 0, execution = "e1") => ({
  kind: "media" as const,
  revision: { execution_id: execution, update },
  media: { mimetype: "application/json", data },
});

/** Open the notebook with `metrics` bound by `e1`. */
const opened = async (operations: ReadonlyArray<string> = reading) => {
  await host.connected();
  await host.send(...snapshot({ operations, records: [variable("v1", "e1", "metrics")] }));
};

/** Rerun the producer: its record goes away while the run is pending, then `v2` binds it. */
const rerun = async () => {
  await host.send(run("c-2", { status: "queued" }), {
    event: "variable.removed",
    id: "c-3",
    data: { id: "v1" },
  });
};
const rebound = () =>
  host.send({ ...variable("v2", "e2", "metrics"), id: "c-4" }, run("c-5", completed));

describe("mo-value hosts", () => {
  test("read their selector's pointer as Arrow or JSON and show a scalar as text", async () => {
    const total = mount("metrics.total");
    const updated = next(total, "marimo-value-updated");
    await opened();

    const request = await host.read(json("42"));

    expect(request).toEqual({
      name: "metrics.total",
      accept: "application/vnd.apache.arrow.stream,application/json",
    });
    expect((await updated).detail).toEqual({ selector: "metrics.total", value: 42 });
    expect(total.textContent).toBe("42");
    expect(total.getAttribute("data-state")).toBe("ready");
    expect(total.hasAttribute("aria-busy")).toBe(false);
  });

  test("expose the value as a non-enumerable, read-only marimoValue", async () => {
    const metrics = mount("metrics");
    await opened();
    await host.read(json('{"total":42}'));
    await reaches(metrics, "ready");

    expect(metrics.marimoValue).toEqual({ total: 42 });
    expect(Object.keys(metrics)).not.toContain("marimoValue");
    expect(Reflect.set(metrics, "marimoValue", 1)).toBe(false);
    expect(metrics.textContent).toBe('{"total":42}');
  });

  test("of one selector share one read and each receive their own copy and event", async () => {
    const first = mount("metrics");
    const second = mount("metrics");
    const events = [next(first, "marimo-value-updated"), next(second, "marimo-value-updated")];
    await opened();
    await host.read(json('{"total":42}'));
    await Promise.all(events);

    expect(first.marimoValue).toEqual(second.marimoValue);
    expect(first.marimoValue).not.toBe(second.marimoValue);
  });

  test("read a value view.toml declares by its name and follow its variable", async () => {
    const counts = mount("order-counts");
    await opened();
    const request = await host.read(json('{"north":2}'));
    await reaches(counts, "ready");

    expect(request.name).toBe("order-counts");
    expect(counts.marimoValue).toEqual({ north: 2 });

    await rerun();
    await reaches(counts, "updating");
    await rebound();
    await host.read(json('{"north":3}', 0, "e2"));
    await reaches(counts, "ready");
    expect(counts.marimoValue).toEqual({ north: 3 });
  });

  test("keep their value while a rerun is pending, then show the new one", async () => {
    const total = mount("metrics.total");
    await opened();
    await host.read(json("42"));
    await reaches(total, "ready");

    await rerun();
    await reaches(total, "updating");
    expect(total.getAttribute("aria-busy")).toBe("true");
    expect(total.marimoValue).toBe(42);
    expect(total.textContent).toBe("42");

    const updated = next(total, "marimo-value-updated");
    await rebound();
    await host.read(json("43", 0, "e2"));
    expect((await updated).detail).toEqual({ selector: "metrics.total", value: 43 });
    expect(total.getAttribute("data-state")).toBe("ready");
  });

  test("say when the execution that bound their value is outdated", async () => {
    const total = mount("metrics.total");
    const freshness = () => [
      total.getAttribute("data-freshness"),
      total.getAttribute("data-freshness-reason"),
    ];
    await opened();
    await host.read(json("42"));
    await reaches(total, "ready");
    expect(freshness()).toEqual(["current", null]);

    await host.send(...edited);
    await vi.waitFor(() => expect(freshness()).toEqual(["outdated", "edited"]));
    expect(total.getAttribute("data-state")).toBe("ready");

    await host.send({ ...variable("v1", "e1", "metrics", 1), id: "c-2" });
    await reaches(total, "updating");
    expect(freshness()).toEqual(["outdated", "updated"]);

    await rerun();
    await vi.waitFor(() => expect(freshness()).toEqual(["outdated", "replaced"]));
  });

  test("discard an answer older than their record and read again", async () => {
    const total = mount("metrics.total");
    await host.connected();
    await host.send(
      ...snapshot({ operations: reading, records: [variable("v1", "e1", "metrics", 1)] }),
    );

    await host.read(json("41", 0));
    await host.read(json("42", 1));

    await reaches(total, "ready");
    expect(total.textContent).toBe("42");
  });

  test("show their new target when mo-value changes", async () => {
    const element = mount("metrics.total");
    await opened();
    await host.read(json("42"));
    await reaches(element, "ready");

    element.setAttribute("mo-value", "metrics.label");
    const request = await host.read(json('"Ada"'));

    expect(request.name).toBe("metrics.label");
    await reaches(element, "ready");
    expect(element.textContent).toBe("Ada");
  });

  test("report a value that kept no representation of its item as unavailable", async () => {
    const element = mount("metrics");
    const failed = next(element, "marimo-value-error");
    await opened();
    const detail =
      "builtins:dict has no representation as application/json. The item at /total is a " +
      'fractions:Fraction with no data rule. Fix: rules.data("fractions:Fraction", float).';
    await host.read({
      kind: "reject",
      problem: ProtocolValues.NotAcceptableProblem.make({
        detail,
        path: "/total",
        value_type: "fractions:Fraction",
        accept: ["application/json"],
        available: ["*/*"],
        fix: 'rules.data("fractions:Fraction", float)',
      }),
    });

    expect((await failed).detail).toMatchObject({ code: "value-unavailable", message: detail });
  });

  test("report a recorded value without a representation as unavailable", async () => {
    const element = mount("metrics");
    const failed = next(element, "marimo-value-error");
    await opened();
    const detail = "builtins:dict has no representation as application/json.";
    await host.read({
      kind: "reject",
      problem: ProtocolValues.NotAcceptableProblem.make({ detail, available: [] }),
    });

    expect((await failed).detail).toMatchObject({ code: "value-unavailable", message: detail });
  });

  test("report a read that raised as read-failed with its traceback", async () => {
    const element = mount("metrics");
    const failed = next(element, "marimo-value-error");
    await opened();
    const detail = "Reading the value raised:\nZeroDivisionError: division by zero\n";
    await host.read({ kind: "reject", problem: ProtocolValues.ReadFailedProblem.make({ detail }) });

    expect((await failed).detail).toMatchObject({ code: "read-failed", message: detail });
    expect(element.getAttribute("data-state")).toBe("error");
  });

  test("report a value the view does not declare as not allowed", async () => {
    const element = mount("metrics.secret");
    const failed = next(element, "marimo-value-error");
    await opened();
    await host.read({ kind: "reject", problem: Problems.ForbiddenProblem.make() });

    expect((await failed).detail).toMatchObject({
      selector: "metrics.secret",
      code: "projection-target-not-allowed",
    });
    expect(element.getAttribute("data-state")).toBe("error");
    expect(element.getAttribute("data-marimo-diagnostic-code")).toBe(
      "projection-target-not-allowed",
    );
  });

  test("clear their value on an error", async () => {
    const total = mount("metrics.total");
    await opened();
    await host.read(json("42"));
    await reaches(total, "ready");
    const failed = next(total, "marimo-value-error");

    await rerun();
    await rebound();
    await host.read({ kind: "reject", problem: Problems.NotFoundProblem.make() });

    expect((await failed).detail).toMatchObject({ code: "value-not-found" });
    expect(total.marimoValue).toBeUndefined();
    expect(total.textContent).toBe("");
  });

  test("are missing when no cell binds the name and nothing runs", async () => {
    const element = mount("nothing");
    await opened();

    await reaches(element, "missing");
    expect(element.hasAttribute("aria-busy")).toBe(false);
  });

  test("are forbidden in a view that may not read values", async () => {
    const element = mount("metrics.total");
    const failed = next(element, "marimo-value-error");
    await opened(["runtime.run"]);

    expect((await failed).detail).toMatchObject({ code: "forbidden" });
  });

  test("report an invalid selector", async () => {
    const element = mount("metrics._private");
    const failed = next(element, "marimo-value-error");

    expect((await failed).detail).toMatchObject({
      selector: "metrics._private",
      code: "projection-target-invalid",
    });
    expect(element.getAttribute("data-state")).toBe("error");
  });

  test("keep the page loading until their value arrives", async () => {
    const total = mount("metrics.total");
    await opened();
    await reaches(total, "loading");
    await Promise.resolve();
    expect(readiness.state).toBe("loading");

    await host.read(json("42"));
    await readiness.ready();
    expect(total.getAttribute("data-state")).toBe("ready");
  });
});

/** The notebook source a host names for Lens. */
const lens = (element: Element) => ({
  cellId: element.getAttribute("data-marimo-lens-cell-id"),
  selector: element.getAttribute("data-marimo-lens-selector"),
});

describe("mo-value Lens provenance", () => {
  test("names the cell that bound the value and the host's selector", async () => {
    const total = mount("metrics.total");
    await opened();
    await host.read(json("42"));
    await reaches(total, "ready");

    expect(lens(total)).toEqual({ cellId: "c1", selector: "metrics.total" });
    expect(total.getAttribute("data-marimo-lens-label")).toBe("metrics.total");
  });

  test("names the value's cell while a rerun is pending, then the cell that binds it next", async () => {
    const total = mount("metrics.total");
    await opened();
    await host.read(json("42"));
    await reaches(total, "ready");

    await rerun();
    await reaches(total, "updating");
    expect(lens(total)).toEqual({ cellId: "c1", selector: "metrics.total" });

    await host.send(
      { ...execution("e2", "c2"), id: "c-4" },
      { ...variable("v2", "e2", "metrics"), id: "c-5" },
      run("c-6", completed),
    );
    await host.read(json("43", 0, "e2"));
    await reaches(total, "ready");
    expect(lens(total)).toEqual({ cellId: "c2", selector: "metrics.total" });
  });

  test("names nothing once no cell binds the name", async () => {
    const total = mount("metrics.total");
    await opened();
    await host.read(json("42"));
    await reaches(total, "ready");

    await host.send({ event: "variable.removed", id: "c-2", data: { id: "v1" } });
    await reaches(total, "missing");

    expect(lens(total)).toEqual({ cellId: null, selector: null });
  });

  test("names the new selector once mo-value changes", async () => {
    const element = mount("metrics.total");
    await opened();
    await host.read(json("42"));
    await reaches(element, "ready");

    element.setAttribute("mo-value", "metrics.label");
    await host.read(json('"Ada"'));
    await reaches(element, "ready");

    expect(lens(element)).toEqual({ cellId: "c1", selector: "metrics.label" });
  });
});
