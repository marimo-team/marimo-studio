import { it } from "@effect/vitest";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { openRecording } from "@marimo-team/marimo-export";
import { Arbitrary, Deferred, Effect, Fiber, Queue, Ref, Schema, Stream } from "effect";
import { HttpBody, HttpClient, HttpClientRequest } from "effect/http";
import { TestClock } from "effect/testing";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import { expect, test } from "vite-plus/test";

import * as Snapshot from "../src/Snapshot.ts";
import { filtered, retries } from "./transport-contract.ts";

// marimo-export's recording fixtures and validity cases, copied from its
// recording specification.
const protocol = new URL("../../../tests/fixtures/recording/", import.meta.url);
const fixture = new URL("report/", protocol);

type Json = Schema.Json;

const Case = Schema.Struct({
  name: Schema.String,
  target: Schema.Literals(["manifest", "state"]),
  path: Schema.Array(Schema.Union([Schema.String, Schema.Number])),
  value: Schema.Json,
});
type Case = typeof Case.Type;
const suite = Schema.decodeSync(
  Schema.fromJsonString(Schema.Struct({ cases: Schema.Array(Case), valid: Schema.Array(Case) })),
)(readFileSync(new URL("cases.json", protocol), "utf8"));

const root = "http://view.test/report/";

/** The files a static server holds, by URL. */
type Files = ReadonlyMap<string, Uint8Array<ArrayBuffer>>;

const fixtureFiles: Files = new Map(
  [
    "recording.json",
    ...["states", "media"].flatMap((folder) =>
      readdirSync(new URL(`${folder}/`, fixture)).map((name) => `${folder}/${name}`),
    ),
  ].map((path) => [`${root}${path}`, new Uint8Array(readFileSync(new URL(path, fixture)))]),
);

const encoder = new TextEncoder();
const decodeJson = Schema.decodeUnknownSync(Schema.fromJsonString(Schema.Json));
const parsed = (files: Files, path: string) =>
  decodeJson(new TextDecoder().decode(files.get(`${root}${path}`)));

const StateRefs = Schema.Struct({
  states: Schema.Array(
    Schema.Struct({ state: Schema.Struct({ sha256: Schema.String, size: Schema.Number }) }),
  ),
});
const stateRefs = Schema.decodeUnknownSync(StateRefs);

const digest = (bytes: Uint8Array) => createHash("sha256").update(bytes).digest("hex");

const isArray = Schema.is(Schema.Array(Schema.Json));
const isRecord = Schema.is(Schema.Record(Schema.String, Schema.Json));

/** `value` with `replacement` at `path`. */
const replaced = (value: Json, path: ReadonlyArray<string | number>, replacement: Json): Json => {
  const [key, ...rest] = path;
  if (key === undefined) {
    return replacement;
  }
  if (isArray(value)) {
    return value.map((item, index) => (index === key ? replaced(item, rest, replacement) : item));
  }
  if (isRecord(value)) {
    const name = String(key);
    return Object.fromEntries([
      ...Object.entries(value),
      [name, replaced(value[name] ?? null, rest, replacement)],
    ]);
  }
  return value;
};

/** `files` with the manifest and the state at `index` as `change` returns them. */
const changed = (
  files: Files,
  change: (manifest: Json, state: Json) => readonly [Json, Json],
  index = 0,
): Files => {
  const before = parsed(files, "recording.json");
  const ref = stateRefs(before).states[index]?.state;
  const [manifest, state] = change(before, parsed(files, `states/${ref?.sha256}.json`));
  const bytes = encoder.encode(JSON.stringify(state));
  const sha256 = digest(bytes);
  const pointed = replaced(manifest, ["states", index, "state"], {
    sha256,
    size: bytes.byteLength,
  });
  return new Map([
    ...files,
    [`${root}recording.json`, encoder.encode(JSON.stringify(pointed))],
    [`${root}states/${sha256}.json`, bytes],
  ]);
};

const served = (files: Files) => {
  const requested: Array<string> = [];
  const fetch: typeof globalThis.fetch = async (input) => {
    const url = new Request(input).url;
    requested.push(url);
    const body = files.get(url);
    return body === undefined
      ? new Response("missing", { status: 404 })
      : new Response(body, { headers: { "content-type": "application/octet-stream" } });
  };
  return { requested, fetch };
};

const loaded = (files: Files = fixtureFiles, options: Partial<Snapshot.Options> = {}) => {
  const { requested, fetch } = served(files);
  const recorded = Snapshot.open({ recording: new URL(root), fetch, ...options });
  recorded.catch(() => {});
  return { requested, recorded };
};

/** `program` against the snapshot host of `recorded`. */
const against = (recorded: Promise<Snapshot.Recorded> = loaded().recorded) =>
  Effect.provide(Snapshot.layer(recorded));

const text = <E>(stream: Stream.Stream<Uint8Array, E>, until: (all: string) => boolean) =>
  stream.pipe(
    Stream.decodeText,
    Stream.scan(
      () => "",
      (all, chunk) => all + chunk,
    ),
    Stream.takeUntil(until),
    Stream.runLast,
    Effect.map((all) => (all._tag === "Some" ? all.value : "")),
  );

const API = "notebooks/n1";

const decodeJsonBody = Schema.decodeUnknownEffect(Schema.Json);

const value = (name: string, query: Record<string, string> = {}) =>
  Effect.gen(function* () {
    const response = yield* HttpClient.get(`/${API}/studio/values/${encodeURIComponent(name)}`, {
      urlParams: query,
    });
    return { status: response.status, body: yield* decodeJsonBody(yield* response.json) };
  });

const decodeHandle = Schema.decodeUnknownEffect(
  Schema.Struct({ value: Schema.Struct({ media_id: Schema.String }) }),
);

/** The bytes of the handle `read` answered, as text. */
const bytesOf = (read: { readonly body: Json }) =>
  Effect.gen(function* () {
    const handle = (yield* decodeHandle(read.body)).value;
    const response = yield* HttpClient.get(`/${API}/studio/media/${handle.media_id}`);
    return new TextDecoder().decode(new Uint8Array(yield* response.arrayBuffer));
  });

const total = value("total", { accept: "application/json" });
const pinnedTotal = value("total", {
  accept: "application/json",
  execution_id: "e-7",
  update: "0",
});

/** The next state `page` switches to. */
const next = (page: Snapshot.Recorded) =>
  new Promise<Snapshot.Shown>((resolve) => {
    const stop = page.subscribe((shown) => {
      stop();
      resolve(shown);
    });
  });

let sends = 0;

const sendValues = (values: Snapshot.Values) =>
  HttpClient.execute(
    HttpClientRequest.post(`/${API}/runtime/studio/widgets/send`).pipe(
      HttpClientRequest.setHeader("idempotency-key", `send-${++sends}`),
      HttpClientRequest.bodyJsonUnsafe({ kind: "set_values", values }),
    ),
  );

it.effect("streams the recorded catalog up to ready, then only heartbeats", () =>
  Effect.gen(function* () {
    const response = yield* HttpClient.get("/events");
    const events = yield* Effect.forkChild(text(response.stream, (all) => all.includes(": ping")));
    yield* TestClock.adjust("15 seconds");
    const body = yield* Fiber.join(events);
    expect(body.match(/^event: .*/gm)).toEqual([
      "event: host",
      "event: project",
      "event: notebook",
      "event: ready",
    ]);
    expect(body).toContain("id: catalog-1\nevent: ready\ndata: {}\n\n: ping\n\n");
    const played = '"operations":["studio.value.read","studio.widget.read","studio.widget.send"]';
    expect(body.match(/"operations":\[[^\]]*\]/g)).toEqual([played, '"operations":[]', played]);
  }).pipe(against()),
);

it.effect("starts a resumed stream with reset, then the default state's snapshot", () =>
  Effect.gen(function* () {
    const response = yield* HttpClient.get(`/${API}/events`, {
      headers: { "last-event-id": "notebook-7" },
    });
    const body = yield* text(response.stream, (all) => all.includes("event: ready"));
    expect(body.match(/^event: .*/gm)?.slice(0, 2)).toEqual(["event: reset", "event: notebook"]);
    expect(body).toContain("id: notebook-7\nevent: ready");
  }).pipe(against()),
);

it.effect("answers a recorded read by name with its revision and a handle to its bytes", () =>
  Effect.gen(function* () {
    const read = yield* total;
    expect(read).toEqual({
      status: 200,
      body: {
        variable_id: "e-7-summary",
        revision: { execution_id: "e-7", update: 0 },
        accepted: "application/json",
        value: {
          kind: "handle",
          media_id: expect.any(String),
          mimetype: "application/json",
          size: 2,
        },
      },
    });
    expect(yield* bytesOf(read)).toBe("42");
  }).pipe(against()),
);

it.effect("answers a read without accept with the recorded answer", () =>
  Effect.gen(function* () {
    expect(yield* value("total")).toMatchObject({
      status: 200,
      body: { accepted: "application/json" },
    });
  }).pipe(against()),
);

it.effect("checks the requested revision before fetching recorded media", () => {
  const { requested, recorded } = loaded();
  return Effect.gen(function* () {
    for (const query of [
      "execution_id=e-7",
      "update=0",
      "execution_id=e-7&update=00",
      "execution_id=e-7&update=0&update=0",
    ]) {
      const reply = yield* HttpClient.get(`/${API}/studio/values/total?${query}`);
      expect(reply.status).toBe(400);
      expect(yield* reply.json).toMatchObject({ type: "urn:marimo:problem:invalid-request" });
    }
    expect(yield* value("total", { execution_id: "e-7", update: "1" })).toMatchObject({
      status: 409,
      body: { type: "urn:marimo:problem:conflict" },
    });
    expect(requested).not.toContain(WEEKLY_TOTAL);
    const read = yield* pinnedTotal;
    expect(read.status).toBe(200);
    expect(yield* bytesOf(read)).toBe("42");
  }).pipe(against(recorded));
});

it.effect("answers a read in types the recording lacks not-acceptable with the type it holds", () =>
  Effect.gen(function* () {
    expect(yield* value("total", { accept: "image/png,*/*" })).toMatchObject({
      status: 406,
      body: { type: "urn:marimo-studio:problem:not-acceptable", available: ["application/json"] },
    });
  }).pipe(against()),
);

it.effect("answers a name the view does not declare forbidden", () =>
  Effect.gen(function* () {
    expect(yield* value("summary.secret", { accept: "application/json" })).toMatchObject({
      status: 403,
      body: { type: "urn:marimo:problem:forbidden" },
    });
  }).pipe(against()),
);

it.effect("answers a declared value no variable binds in the shown state not-found", () => {
  const files = changed(fixtureFiles, (manifest, state) => [
    replaced(manifest, ["extensions", Snapshot.VALUES], {
      data: { names: ["total", "order-counts"] },
      media: {},
    }),
    state,
  ]);
  return Effect.gen(function* () {
    expect(yield* value("order-counts", { accept: "application/json" })).toMatchObject({
      status: 404,
      body: { type: "urn:marimo:problem:not-found" },
    });
    expect(yield* value("summary.secret", { accept: "application/json" })).toMatchObject({
      status: 403,
      body: { type: "urn:marimo:problem:forbidden" },
    });
  }).pipe(against(loaded(files).recorded));
});

it.effect("refuses an accept list that names no media type", () =>
  Effect.gen(function* () {
    expect(yield* value("total", { accept: "not a type" })).toMatchObject({
      status: 400,
      body: { type: "urn:marimo:problem:invalid-request" },
    });
  }).pipe(against()),
);

/** The fixture with read `total@display`, recorded as the runtime's own rendering. */
const withDisplay = () =>
  changed(fixtureFiles, (manifest, state) => {
    const reads = isRecord(state) && isRecord(state["reads"]) ? state["reads"] : null;
    const display = [
      [["accept"], ["*/*"]],
      [["accepted"], "*/*"],
      [["media", "mimetype"], "text/plain"],
    ] as const;
    const read = display.reduce<Json>(
      (item, [path, replacement]) => replaced(item, path, replacement),
      reads?.["total"] ?? null,
    );
    return [manifest, replaced(state, ["reads", "total@display"], read)];
  });

it.effect("answers */* with the recorded display and a media type with recorded data alone", () =>
  Effect.gen(function* () {
    expect(yield* value("total@display", { accept: "*/*" })).toMatchObject({
      status: 200,
      body: { accepted: "*/*" },
    });
    expect(yield* value("total", { accept: "*/*,application/json" })).toMatchObject({
      status: 200,
      body: { accepted: "application/json" },
    });
    expect(yield* value("total@display", { accept: "text/plain" })).toMatchObject({
      status: 406,
      body: { available: ["*/*"] },
    });
  }).pipe(against(loaded(withDisplay()).recorded)),
);

it.effect("replays a recorded problem in the types it was recorded in", () => {
  const expected = {
    type: "urn:marimo-studio:problem:not-acceptable",
    title: "Not acceptable",
    status: 406,
    detail:
      "builtins:list has no representation as application/json. The item at /0 is a " +
      'fractions:Fraction with no data rule. Fix: rules.data("fractions:Fraction", float).',
  };
  const files = changed(fixtureFiles, (manifest, state) => [
    manifest,
    replaced(state, ["read_problems"], {
      "order-counts": {
        variable: "orders",
        variable_id: "e-7-orders",
        pointer: "",
        accept: ["application/json"],
        revision: { execution_id: "e-7", update: 0 },
        problem: expected,
      },
    }),
  ]);
  return Effect.gen(function* () {
    expect(
      yield* value("order-counts", {
        accept: "application/json",
        execution_id: "e-7",
        update: "0",
      }),
    ).toEqual({
      status: 406,
      body: expected,
    });
    expect(yield* value("order-counts", { execution_id: "e-7", update: "1" })).toMatchObject({
      status: 409,
      body: { type: "urn:marimo:problem:conflict" },
    });
    expect(yield* value("order-counts")).toEqual({ status: 406, body: expected });
    expect(yield* value("order-counts", { accept: "*/*" })).toMatchObject({
      status: 406,
      body: { available: [] },
    });
  }).pipe(against(loaded(files).recorded));
});

it.effect("refuses an edit for a different recorded runtime", () =>
  Effect.gen(function* () {
    const response = yield* HttpClient.execute(
      HttpClientRequest.post(`/${API}/runtime/studio/widgets/send?runtime_id=previous`).pipe(
        HttpClientRequest.setHeader("idempotency-key", "edit"),
        HttpClientRequest.bodyJsonUnsafe({ kind: "set_values", values: { "c1-0": 14 } }),
      ),
    );
    expect(response.status).toBe(409);
  }).pipe(against()),
);

it.effect("answers the recorded widget state", () =>
  Effect.gen(function* () {
    const response = yield* HttpClient.get(`/${API}/runtime/studio/widgets`);
    expect(yield* response.json).toEqual({ runtime_id: "r1", values: { "c1-0": 7 }, models: [] });
  }).pipe(against()),
);

it.effect("sets a recorded control by its variable when the page shows it", () =>
  Effect.gen(function* () {
    const source = Snapshot.fromRecorded(loaded().recorded);
    const control = { id: "c1-0", dropdown: false, shown: true };
    const sent: Array<Snapshot.Values> = [];
    const http = yield* Snapshot.make({
      ...source,
      controls: Effect.succeed(
        new Map([
          ["days", control],
          ["region", { id: "c1-1", dropdown: true, shown: true }],
          ["secret", { id: "c1-2", dropdown: false, shown: false }],
        ]),
      ),
      send: (values) => {
        sent.push(values);
        return source.send({ "c1-0": 14 });
      },
    });
    const set = (controls: Snapshot.Values) =>
      http.post(`${API}/runtime/studio/widgets/send`, {
        headers: { "idempotency-key": `set-${++sends}` },
        body: HttpBody.jsonUnsafe({ kind: "set_controls", controls }),
      });

    expect((yield* set({ days: 14, region: "North" })).status).toBe(202);
    expect((yield* set({ region: null })).status).toBe(202);
    expect((yield* set({ days: 14, secret: 1 })).status).toBe(403);
    expect((yield* set({ unplanned: 1 })).status).toBe(501);
    expect(sent).toEqual([{ "c1-0": 14, "c1-1": ["North"] }, { "c1-1": [] }]);
  }),
);

it.effect("answers every other mutation unsupported-operation", () =>
  Effect.gen(function* () {
    const response = yield* HttpClient.execute(
      HttpClientRequest.post(`/${API}/runtime/runs`).pipe(
        HttpClientRequest.setHeader("idempotency-key", "k"),
        HttpClientRequest.bodyJsonUnsafe({ cells: [] }),
      ),
    );
    expect(response.status).toBe(501);
    expect(yield* response.json).toMatchObject({
      type: "urn:marimo:problem:unsupported-operation",
    });
  }).pipe(against()),
);

it.effect("answers a notebook the recording does not list not-found", () =>
  Effect.gen(function* () {
    const response = yield* HttpClient.get("/notebooks/nb-other/events");
    expect(response.status).toBe(404);
  }).pipe(against()),
);

const decodeProblem = Schema.decodeUnknownEffect(Problems.UnknownProblem);

/** The status of the notebook stream of the recording `files` hold, and its problem's detail. */
const opened = (files: Files) =>
  Effect.gen(function* () {
    const response = yield* HttpClient.get(`/${API}/events`);
    if (response.status === 200) {
      return { status: 200, detail: "" };
    }
    const problem = yield* decodeProblem(yield* response.json);
    return { status: response.status, detail: problem.detail ?? "" };
  }).pipe(against(loaded(files).recorded));

const mutated = (item: Case): Files => {
  if (item.target === "state") {
    return changed(fixtureFiles, (manifest, state) => [
      manifest,
      replaced(state, item.path, item.value),
    ]);
  }
  const manifest = replaced(parsed(fixtureFiles, "recording.json"), item.path, item.value);
  return new Map([
    ...fixtureFiles,
    [`${root}recording.json`, encoder.encode(JSON.stringify(manifest))],
  ]);
};

it.effect.each(suite.cases.map((item) => [item.name, item] as const))(
  "answers not-found for a recording marimo-export's reader refuses: %s",
  ([_name, item]) =>
    Effect.gen(function* () {
      const { status, detail } = yield* opened(mutated(item));
      expect(status).toBe(404);
      expect(detail).toMatch(/recording|State/);
    }),
);

it.effect.each(suite.valid.map((item) => [item.name, item] as const))(
  "opens a recording marimo-export's reader accepts: %s",
  ([_name, item]) =>
    Effect.gen(function* () {
      expect(yield* opened(mutated(item))).toEqual({ status: 200, detail: "" });
    }),
);

it.effect("answers not-found for a state whose bytes differ from its digest", () =>
  Effect.gen(function* () {
    const [entry] = stateRefs(parsed(fixtureFiles, "recording.json")).states;
    const path = `${root}states/${entry?.state.sha256}.json`;
    const tampered = new Map(fixtureFiles);
    tampered.set(
      path,
      encoder.encode(new TextDecoder().decode(fixtureFiles.get(path)).replace("42", "43")),
    );
    expect(yield* opened(tampered)).toMatchObject({ status: 404 });
  }),
);

it.effect("fetches the manifest and the default state alone", () => {
  const { requested, recorded } = loaded();
  return Effect.gen(function* () {
    yield* (yield* HttpClient.get(`/${API}/runtime/studio/widgets`)).json;
    const [weekly] = stateRefs(parsed(fixtureFiles, "recording.json")).states;
    expect(requested).toEqual([
      `${root}recording.json`,
      `${root}states/${weekly?.state.sha256}.json`,
    ]);
  }).pipe(against(recorded));
});

it.effect("control values a state records switch every answer to that state", () => {
  const { recorded } = loaded();
  return Effect.gen(function* () {
    const page = yield* Effect.promise(() => recorded);
    const switched = next(page);
    const response = yield* sendValues({ "c1-0": 14 });
    expect(response.status).toBe(202);
    expect(yield* response.json).toMatchObject({ id: "r1" });
    yield* Effect.promise(() => switched);
    expect(yield* bytesOf(yield* total)).toBe("84");
    expect(page.shown()).toMatchObject({ id: "fortnight", missing: false });
  }).pipe(against(recorded));
});

it.effect("widget reads and writes follow the committed state's control IDs", () => {
  const files = changed(
    fixtureFiles,
    (manifest, state) => [
      manifest,
      replaced(replaced(state, ["controls", "days", "object_id"], "c1-1"), ["widgets", "values"], {
        "c1-1": 14,
      }),
    ],
    1,
  );
  const { recorded } = loaded(files);
  return Effect.gen(function* () {
    const page = yield* Effect.promise(() => recorded);
    const switched = next(page);
    expect((yield* sendValues({ "c1-1": 14 })).status).toBe(501);
    expect((yield* sendValues({ "c1-0": 14 })).status).toBe(202);
    yield* Effect.promise(() => switched);

    const widgets = yield* HttpClient.get(`/${API}/runtime/studio/widgets`);
    expect(yield* widgets.json).toMatchObject({ values: { "c1-1": 14 } });
    expect((yield* sendValues({ "c1-0": 7 })).status).toBe(501);
    const returned = next(page);
    expect((yield* sendValues({ "c1-1": 7 })).status).toBe(202);
    yield* Effect.promise(() => returned);
    expect(yield* (yield* HttpClient.get(`/${API}/runtime/studio/widgets`)).json).toMatchObject({
      values: { "c1-0": 7 },
    });
  }).pipe(against(recorded));
});

it.effect("a switch sends reset and the new state's snapshot on an open stream", () =>
  Effect.gen(function* () {
    const response = yield* HttpClient.get(`/${API}/events`);
    const started = yield* Deferred.make<void>();
    const events = yield* Effect.forkChild(
      text(
        response.stream.pipe(Stream.tap(() => Deferred.succeed(started, undefined))),
        (all) => (all.match(/event: ready/g) ?? []).length === 2,
      ),
    );
    yield* Deferred.await(started);
    yield* sendValues({ "c1-0": 14 });
    const body = yield* Fiber.join(events);
    const names: Array<string> = body.match(/^event: .*/gm) ?? [];
    expect(names.slice(names.indexOf("event: reset"))).toEqual([
      "event: reset",
      "event: notebook",
      "event: cell",
      "event: cell",
      "event: document",
      "event: runtime",
      "event: execution",
      "event: variable",
      "event: execution",
      "event: variable",
      "event: output",
      "event: ready",
    ]);
    expect(body.slice(body.indexOf("event: reset"))).toContain("Total: 84");
  }).pipe(against()),
);

it.effect("a stream opened while switches commit ends on the state the page shows", () => {
  const commits: Array<() => boolean> = [];
  const { fetch } = served(fixtureFiles);
  const recorded = Snapshot.open({
    recording: new URL(root),
    fetch,
    swap: async (apply) => void commits.push(apply),
  });
  return Effect.gen(function* () {
    const page = yield* Effect.promise(() => recorded);
    const switching = page.set({ "c1-0": 14 });
    yield* Effect.promise(() => Promise.resolve());
    const response = yield* HttpClient.get(`/${API}/events`);
    const body = yield* Effect.forkChild(text(response.stream, (all) => all.includes("Total: 84")));
    while (commits.length === 0) {
      yield* Effect.promise(
        () =>
          new Promise((resolve) => {
            setImmediate(resolve);
          }),
      );
    }
    commits.shift()?.();
    yield* Effect.promise(() => switching);
    expect(page.shown().id).toBe("fortnight");
    expect(yield* Fiber.join(body)).toContain("Total: 84");
  }).pipe(against(recorded));
});

it.effect("runs the source's notebook stream once for each stream a client opens", () =>
  Effect.gen(function* () {
    const source = Snapshot.fromRecorded(loaded().recorded);
    const runs = yield* Ref.make(0);
    const http = yield* Snapshot.make({
      ...source,
      notebook: Stream.unwrap(
        Effect.as(
          Ref.update(runs, (count) => count + 1),
          source.notebook,
        ),
      ),
    });
    for (let stream = 0; stream < 2; stream++) {
      const response = yield* http.get(`/${API}/events`);
      yield* text(response.stream, (all) => all.includes("event: ready"));
    }
    expect(yield* Ref.get(runs)).toBe(2);
  }),
);

test("a switch commits once, through the page's swap, after its state loaded", async () => {
  const commits: Array<string> = [];
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  const { recorded } = loaded(fixtureFiles, {
    swap: async (apply) => {
      await held;
      apply();
      commits.push("applied");
    },
  });
  const page = await recorded;
  const heard: Array<string> = [];
  page.subscribe((shown) => heard.push(shown.id));
  const switching = page.set({ "c1-0": 14 });

  await new Promise((resolve) => {
    setTimeout(resolve, 0);
  });
  expect(page.shown().id).toBe("weekly");
  release();
  await switching;

  expect(commits).toEqual(["applied"]);
  expect(heard).toEqual(["fortnight"]);
  expect(page.shown().id).toBe("fortnight");
});

test("values no state records keep the shown state and mark it missing", async () => {
  const page = await loaded().recorded;

  await page.set({ "c1-0": 21 });
  expect(page.shown()).toMatchObject({ id: "weekly", missing: true });

  await page.set({ "c1-0": 7 });
  expect(page.shown()).toMatchObject({ id: "weekly", missing: false });
});

test("a slider value off by rounding selects the recorded state", async () => {
  const page = await loaded().recorded;

  await page.set({ "c1-0": 14.000000000000002 });
  expect(page.shown()).toMatchObject({ id: "fortnight", missing: false });
});

/**
 * The fixture's recording with one state per value of its `days` control,
 * named `s0`, `s1`, and so on, each its weekly state with that value.
 */
const recordingOf = (days: ReadonlyArray<number>): Files => {
  const manifest = parsed(fixtureFiles, "recording.json");
  const weekly = stateRefs(manifest).states[0]?.state.sha256;
  const base = parsed(fixtureFiles, `states/${weekly}.json`);
  const files = new Map(fixtureFiles);
  const states: Array<Json> = [];
  for (const [index, value] of days.entries()) {
    const bytes = encoder.encode(
      JSON.stringify(replaced(base, ["widgets", "values"], { "c1-0": value })),
    );
    const sha256 = digest(bytes);
    files.set(`${root}states/${sha256}.json`, bytes);
    states.push({
      names: [`s${index}`],
      inputs: { days: value },
      state: { sha256, size: bytes.byteLength },
    });
  }
  const changed = replaced(replaced(manifest, ["states"], states), ["default"], "s0");
  files.set(`${root}recording.json`, encoder.encode(JSON.stringify(changed)));
  return files;
};

// Values around one base that differ only past 15 significant digits, as a
// float step can.
const Days = Schema.Struct({
  base: Schema.Finite.check(Schema.isBetween({ minimum: -1e6, maximum: 1e6 })),
  nudges: Schema.Array(Schema.Literals([0, 1, 2, -1, 1e6])).check(
    Schema.isMinLength(1),
    Schema.isMaxLength(4),
  ),
});
const days = Arbitrary.map(Arbitrary.schema(Days), ({ base, nudges }) => {
  const all = nudges.map((nudge) => base * (1 + nudge * Number.EPSILON));
  // marimo-export refuses a recording with two states of one input vector.
  return all.filter(
    (value, index) => all.findIndex((other) => `${other}` === `${value}`) === index,
  );
});

it.effect.prop(
  "control values select the state marimo-export resolves for them, for every recorded state",
  [days],
  ([values]) =>
    Effect.promise(async () => {
      const files = recordingOf(values);
      const page = await loaded(files).recorded;
      const recording = await openRecording(new URL(root), { fetch: served(files).fetch });
      for (const value of values) {
        await page.set({ "c1-0": value });
        const resolved = await recording.state({ days: value });
        const shown = page.shown();
        if (shown.missing) {
          return false;
        }
        if (
          !Object.is(
            shown.state.widgets?.values["c1-0"],
            resolved.snapshot().widgets?.values["c1-0"],
          )
        ) {
          return false;
        }
      }
      return true;
    }),
  { arbitrary: { runs: 60 } },
);

test("a later change wins over one still loading", async () => {
  const page = await loaded().recorded;

  const slow = page.set({ "c1-0": 14 });
  const back = page.set({ "c1-0": 7 });
  await Promise.all([slow, back]);

  expect(page.shown()).toMatchObject({ id: "weekly", missing: false });
});

test("a later choice supersedes a switch waiting for the page to commit", async () => {
  const queued = Promise.withResolvers<() => boolean>();
  const finished = Promise.withResolvers<void>();
  const { recorded } = loaded(fixtureFiles, {
    swap: (apply) => {
      queued.resolve(apply);
      return finished.promise;
    },
  });
  const page = await recorded;
  const heard: Array<string> = [];
  page.subscribe((shown) => heard.push(shown.id));
  const switching = page.set({ "c1-0": 14 });
  const commit = await queued.promise;

  await page.set({ "c1-0": 7 });
  commit();
  finished.resolve();
  await switching;

  expect(page.shown()).toMatchObject({ id: "weekly", missing: false });
  expect(heard).toEqual([]);
});

it.effect("a write to a control the export did not record is unsupported", () =>
  Effect.gen(function* () {
    expect((yield* sendValues({ "Other-0": 1 })).status).toBe(501);
  }).pipe(against()),
);

it.effect("a recording without inputs answers control values unsupported", () => {
  const one = changed(fixtureFiles, (manifest, state) => {
    const [weekly = null] =
      isRecord(manifest) && isArray(manifest["states"]) ? manifest["states"] : [];
    const single = replaced(replaced(manifest, ["inputs"], {}), ["states"], [weekly]);
    return [
      replaced(single, ["states", 0, "inputs"], {}),
      replaced(replaced(state, ["controls"], {}), ["widgets"], null),
    ];
  });
  return Effect.gen(function* () {
    expect((yield* sendValues({ "c1-0": 14 })).status).toBe(501);
  }).pipe(against(loaded(one).recorded));
});

/** The notebook stream's snapshot, up to `ready`. */
const notebookSnapshot = Effect.gen(function* () {
  const response = yield* HttpClient.get(`/${API}/events`);
  return yield* text(response.stream, (all) => all.includes("event: ready"));
});

/** The catalog stream's snapshot, up to `ready`. */
const catalogSnapshot = Effect.gen(function* () {
  const response = yield* HttpClient.get("/events");
  return yield* text(response.stream, (all) => all.includes("event: ready"));
});

it.effect(
  "lists playback operations on the notebook event stream initially and after a switch",
  () => {
    const played = '"operations":["studio.value.read","studio.widget.read","studio.widget.send"]';
    const { recorded } = loaded();
    return Effect.gen(function* () {
      const page = yield* Effect.promise(() => recorded);
      expect(yield* notebookSnapshot).toContain(played);

      const switched = next(page);
      yield* Effect.promise(() => page.set({ "c1-0": 14 }));
      yield* Effect.promise(() => switched);
      expect(yield* notebookSnapshot).toContain(played);
    }).pipe(against(recorded));
  },
);

it.effect("advertises value reads even when the default state has none", () => {
  const withoutInitialReads = changed(fixtureFiles, (manifest, state) => [
    manifest,
    replaced(replaced(state, ["reads"], {}), ["read_problems"], {}),
  ]);
  const { recorded } = loaded(withoutInitialReads);
  return Effect.gen(function* () {
    const page = yield* Effect.promise(() => recorded);
    expect(yield* catalogSnapshot).toContain('"studio.value.read"');
    expect(yield* notebookSnapshot).toContain('"studio.value.read"');

    const switched = next(page);
    yield* Effect.promise(() => page.set({ "c1-0": 14 }));
    yield* Effect.promise(() => switched);
    expect(yield* bytesOf(yield* total)).toBe("84");
  }).pipe(against(recorded));
});

it.effect("omits widget operations when widgets are absent", () => {
  const noWidgets = changed(fixtureFiles, (manifest, state) => [
    manifest,
    replaced(state, ["widgets"], null),
  ]);
  return Effect.gen(function* () {
    const catalog = yield* catalogSnapshot;
    const stream = yield* notebookSnapshot;
    expect(catalog).toContain('"operations":["studio.value.read"]');
    expect(catalog).not.toContain("studio.widget.read");
    expect(catalog).not.toContain("studio.widget.send");
    expect(stream).toContain('"operations":["studio.value.read"]');
    expect(stream).not.toContain("studio.widget.read");
    expect(stream).not.toContain("studio.widget.send");
  }).pipe(against(loaded(noWidgets).recorded));
});

const WEEKLY_TOTAL = `${root}media/73475cb40a568e8da8a045ced110137e159f890ac4da883b6b17dc651b3a8049`;
const FORTNIGHT_TOTAL = `${root}media/44c8031cb036a7350d8b9b8603af662a4b9cdbd2f96e8d5de5af435c9c35da69`;

/** What each recorded state's `total` read answers: its execution and its bytes. */
const TOTALS = new Map([
  ["weekly", { execution: "e-7", bytes: "42" }],
  ["fortnight", { execution: "e-14", bytes: "84" }],
]);

/**
 * The fixture's server, holding each fetch of a URL the test names until the
 * test releases it, and the page's swaps until the test commits them.
 */
const held = () => {
  const { fetch: serve } = served(fixtureFiles);
  const gates = new Map<string, PromiseWithResolvers<void>>();
  const requested = new Map<string, PromiseWithResolvers<void>>();
  const fetch: typeof globalThis.fetch = async (input, init) => {
    const url = new Request(input).url;
    const gate = gates.get(url);
    if (gate !== undefined) {
      gates.delete(url);
      requested.get(url)?.resolve();
      await gate.promise;
    }
    return serve(input, init);
  };
  const commits: Array<() => boolean> = [];
  const swapped: Array<PromiseWithResolvers<void>> = [];
  const recorded = Snapshot.open({
    recording: new URL(root),
    fetch,
    swap: async (apply) => {
      commits.push(apply);
      swapped.shift()?.resolve();
    },
  });
  return {
    recorded,
    /** Hold the next fetch of `url`. Resolves `requested` when the host makes it. */
    hold: (url: string) => {
      const gate = Promise.withResolvers<void>();
      const asked = Promise.withResolvers<void>();
      gates.set(url, gate);
      requested.set(url, asked);
      return { requested: asked.promise, release: () => gate.resolve() };
    },
    /** The commit of the next switch, once it waits on the page's swap. */
    swap: (): Promise<() => boolean> => {
      const queued = commits.shift();
      if (queued !== undefined) {
        return Promise.resolve(queued);
      }
      const next = Promise.withResolvers<void>();
      swapped.push(next);
      return next.promise.then(() => commits.shift() ?? (() => false));
    },
  };
};

const readTotal = Effect.gen(function* () {
  const read = yield* total;
  return { read, bytes: yield* bytesOf(read) };
});

// A read whose recorded bytes load while a switch commits, along the two
// shortest paths a model of the snapshot host's reads found.
it.effect("a read answers from the state shown when it arrived, while a switch commits", () => {
  const host = held();
  return Effect.gen(function* () {
    const page = yield* Effect.promise(() => host.recorded);
    const switching = page.set({ "c1-0": 14 });
    const commit = yield* Effect.promise(() => host.swap());
    const bytes = host.hold(WEEKLY_TOTAL);
    const read = yield* Effect.forkChild(readTotal);
    yield* Effect.promise(() => bytes.requested);

    commit();
    yield* Effect.promise(() => switching);
    bytes.release();

    const { read: answer, bytes: text } = yield* Fiber.join(read);
    expect(page.shown().id).toBe("fortnight");
    expect(answer.body).toMatchObject({ revision: { execution_id: "e-7" } });
    expect(text).toBe("42");
  }).pipe(against(host.recorded));
});

it.effect("a read never pairs a later state's revision with an earlier state's bytes", () => {
  const host = held();
  return Effect.gen(function* () {
    const page = yield* Effect.promise(() => host.recorded);
    const first = page.set({ "c1-0": 14 });
    (yield* Effect.promise(() => host.swap()))();
    yield* Effect.promise(() => first);
    const back = page.set({ "c1-0": 7 });
    const commit = yield* Effect.promise(() => host.swap());
    const bytes = host.hold(FORTNIGHT_TOTAL);
    const read = yield* Effect.forkChild(readTotal);
    yield* Effect.promise(() => bytes.requested);

    commit();
    yield* Effect.promise(() => back);
    bytes.release();

    const { read: answer, bytes: text } = yield* Fiber.join(read);
    expect(page.shown().id).toBe("weekly");
    expect(answer.body).toMatchObject({ revision: { execution_id: "e-14" } });
    expect(text).toBe("84");
  }).pipe(against(host.recorded));
});

it.effect("a pinned read conflicts when a state switch commits while its bytes load", () => {
  const host = held();
  return Effect.gen(function* () {
    const page = yield* Effect.promise(() => host.recorded);
    const switching = page.set({ "c1-0": 14 });
    const commit = yield* Effect.promise(() => host.swap());
    const bytes = host.hold(WEEKLY_TOTAL);
    const read = yield* Effect.forkChild(pinnedTotal);
    yield* Effect.promise(() => bytes.requested);

    expect(commit()).toBe(true);
    yield* Effect.promise(() => switching);
    bytes.release();

    expect(yield* Fiber.join(read)).toMatchObject({
      status: 409,
      body: { type: "urn:marimo:problem:conflict" },
    });
  }).pipe(against(host.recorded));
});

/**
 * The page's controls, the page's swaps, and value reads interleave. Each
 * step is one caller action between two awaits of the snapshot host.
 */
const Step = Schema.Union([
  Schema.TaggedStruct("Select", { days: Schema.Literals([7, 14, 21]) }),
  Schema.TaggedStruct("Commit", {}),
  Schema.TaggedStruct("Request", {}),
  Schema.TaggedStruct("Release", {}),
]);
type Step = typeof Step.Type;

/** The state a read arrived in, and what it answered. */
interface Arrived {
  readonly arrived: string;
  answer?: { readonly execution: string; readonly bytes: string };
}

/** Wait until every promise the steps settled has run its continuations. */
const settled = () =>
  new Promise((resolve) => {
    setImmediate(resolve);
  });

const runSteps = async (steps: ReadonlyArray<Step>): Promise<boolean> => {
  const gates: Array<() => void> = [];
  const { fetch: serve } = served(fixtureFiles);
  const fetch: typeof globalThis.fetch = async (input, init) => {
    if (new Request(input).url.includes("/media/")) {
      await new Promise<void>((resolve) => {
        gates.push(resolve);
      });
    }
    return serve(input, init);
  };
  const commits: Array<() => boolean> = [];
  const page = await Snapshot.open({
    recording: new URL(root),
    fetch,
    swap: async (apply) => void commits.push(apply),
  });
  const reads: Array<Arrived> = [];
  let latest: number | undefined;
  let busy = 0;
  const track = (work: Promise<void>) => {
    busy += 1;
    void work.finally(() => (busy -= 1));
  };
  const request = () => {
    const read: Arrived = { arrived: page.shown().id };
    reads.push(read);
    track(
      page.read({ name: "total", accept: ["application/json"] }).then(async (answer) => {
        if (answer.kind !== "value") {
          return;
        }
        const value = decodeAnswer(answer.value);
        const media = await page.media(value.value.media_id);
        read.answer = {
          execution: value.revision.execution_id,
          bytes: new TextDecoder().decode(media?.bytes),
        };
      }),
    );
  };
  const holds = () =>
    reads.every(
      ({ arrived, answer }) =>
        answer === undefined ||
        (answer.execution === TOTALS.get(arrived)?.execution &&
          answer.bytes === TOTALS.get(arrived)?.bytes),
    );
  for (const step of steps) {
    switch (step._tag) {
      case "Select":
        latest = step.days;
        track(page.set({ "c1-0": step.days }));
        break;
      case "Commit":
        commits.shift()?.();
        break;
      case "Request":
        request();
        break;
      case "Release":
        gates.shift()?.();
        break;
    }
    await settled();
    if (!holds()) {
      return false;
    }
  }
  // Every switch the page waits on commits, and every read answers.
  while (busy > 0 || commits.length > 0) {
    commits.shift()?.();
    gates.shift()?.();
    await settled();
  }
  if (!holds() || reads.some((read) => read.answer === undefined)) {
    return false;
  }
  // The page shows the state its last recorded choice selects, and keeps the
  // one it shows for a choice no state records.
  const shown = page.shown();
  if (latest === 21) {
    return shown.missing;
  }
  const expected = latest === 14 ? "fortnight" : "weekly";
  return latest === undefined || (shown.id === expected && !shown.missing);
};

const decodeAnswer = Schema.decodeUnknownSync(
  Schema.Struct({
    revision: Schema.Struct({ execution_id: Schema.String }),
    value: Schema.Struct({ media_id: Schema.String }),
  }),
);

it.effect.prop(
  "reads answer from the state they arrived in while the page switches states",
  [Arbitrary.array(Arbitrary.schema(Step), { maxLength: 16 })],
  ([steps]) => Effect.promise(() => runSteps(steps)),
  { arbitrary: { runs: 150 } },
);

it.effect("subscribes to one run's variable records", () =>
  Effect.gen(function* () {
    const body = yield* Effect.flatMap(HttpClient.HttpClient, (http) => filtered(http, "n1"));
    expect(body).toContain('"id":"v-days"');
  }).pipe(against()),
);

it.effect("one run's records include items the recording lists before their execution", () => {
  const files = changed(fixtureFiles, (manifest, state) => {
    const events = isRecord(state) && isArray(state["notebook"]) ? state["notebook"] : [];
    return [
      manifest,
      replaced(state, ["notebook"], [...events.slice(0, -1).toReversed(), ...events.slice(-1)]),
    ];
  });
  return Effect.gen(function* () {
    const body = yield* Effect.flatMap(HttpClient.HttpClient, (http) => filtered(http, "n1"));
    expect(body).toContain('"id":"v-days"');
  }).pipe(against(loaded(files).recorded));
});

it.effect("shares a pending widget send and its accepted response", () =>
  Effect.gen(function* () {
    const source = Snapshot.fromRecorded(loaded().recorded);
    const pending = yield* Queue.unbounded<Deferred.Deferred<boolean>>();
    let sent = 0;
    const http = yield* Snapshot.make({
      ...source,
      send: () =>
        Effect.gen(function* () {
          sent++;
          const decision = yield* Deferred.make<boolean>();
          yield* Queue.offer(pending, decision);
          return (yield* Deferred.await(decision)) ? yield* source.send({ "c1-0": 7 }) : null;
        }),
    });
    yield* retries(
      http,
      "n1",
      Effect.map(
        Queue.take(pending),
        (decision) => (accept) => Effect.asVoid(Deferred.succeed(decision, accept)),
      ),
    );
    expect(sent).toBe(3);
  }),
);
