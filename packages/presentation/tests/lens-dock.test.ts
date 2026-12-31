import type { Schema } from "effect";

import * as Widgets from "@marimo-studio/notebook/Widgets";
import { Stream } from "effect";
import { afterEach, beforeEach, describe, expect, test } from "vite-plus/test";

import type { Lease } from "../src/Connection.ts";

import * as Dock from "../src/dock/Dock.ts";
import {
  closed,
  fakeConnection,
  fakeHost,
  lens,
  notebook,
  opened,
  runtime,
  snapshot,
} from "./fake-notebook.ts";

const DRIVING = [...notebook.operations, "studio.widget.send", "studio.widget.read"];
const SELECTOR = `[${Dock.DOCK_ATTRIBUTE}]`;

const connect = (operations = DRIVING) =>
  host.send(...snapshot({ operations, records: [runtime("rt-1")] }));

/** Answer the page's next read of its widgets: `runtimeId` has the Lenses `ids` open. */
const holds = (runtimeId: string, ...ids: ReadonlyArray<string>) =>
  host.widgets({
    kind: "state",
    state: { runtime_id: runtimeId, values: {}, models: ids.map((id) => opened(id, lens)) },
  });

const widgetMessage = (id: string, message: Schema.Json) => ({
  event: "custom",
  id,
  data: {
    custom: { type: "studio.widget-message", data: { message } },
    time: "2026-11-23T12:00:00Z",
  },
});

const docks = () => [...document.body.querySelectorAll<HTMLElement>(SELECTOR)];

/** The models of the page's docks, by the JSON their elements carry. */
const docked = () =>
  docks().map((dock) => dock.querySelector("marimo-anywidget")?.getAttribute("data-model-id"));

let lease: Lease;
let host: ReturnType<typeof fakeHost>;

beforeEach(async () => {
  document.body.innerHTML = '<main id="app-shell"></main>';
  lease = fakeConnection().hold();
  host = fakeHost(lease);
  await host.connected();
});

afterEach(() => {
  lease.release();
  document.body.replaceChildren();
});

describe("the page's Lens dock", () => {
  test("mounts the notebook's Lens after the page's content, in an element that takes no room", async () => {
    await connect();
    await holds("rt-1", 'm-"1"&');
    await expect.poll(docked).toEqual([JSON.stringify('m-"1"&')]);

    const [element] = docks();
    expect(element?.previousElementSibling?.id).toBe("app-shell");
    expect(element?.closest("#app-shell")).toBeNull();
    expect([element?.style.position, element?.style.height]).toEqual(["fixed", "0px"]);
  });

  test("mounts the new runtime's Lens once the runtime restarts", async () => {
    await connect();
    await holds("rt-1", "m-1");
    await expect.poll(docked).toEqual(['"m-1"']);

    await host.send({ ...runtime("rt-2"), id: "c-2" });
    await expect.poll(docked).toEqual([]);
    await holds("rt-2", "m-2");
    await expect.poll(docked).toEqual(['"m-2"']);
  });

  test("follows a Lens that opens and closes while the page is open", async () => {
    await connect();
    await holds("rt-1");
    await host.send(widgetMessage("c-2", opened("m-1", lens)));
    await expect.poll(docked).toEqual(['"m-1"']);

    await host.send(widgetMessage("c-3", closed("m-1")));
    await expect.poll(docked).toEqual([]);
    await host.send(widgetMessage("c-4", opened("m-2", lens)));
    await expect.poll(docked).toEqual(['"m-2"']);
  });

  test("keeps the mounted Lens across a reset of the stream", async () => {
    await connect();
    await holds("rt-1", "m-1");
    await expect.poll(docked).toEqual(['"m-1"']);
    const [element] = docks();

    await host.send({ event: "reset", id: "c-2", data: {} });
    await connect();
    await holds("rt-1", "m-1");
    await host.send(widgetMessage("c-3", opened("m-2", lens)));
    await host.send(widgetMessage("c-4", closed("m-2")));

    await expect.poll(docked).toEqual(['"m-1"']);
    expect(docks()).toEqual([element]);
  });

  test("shows none on a page that may not drive the notebook's widgets", async () => {
    await connect([...notebook.operations, "studio.widget.read"]);
    await holds("rt-1", "m-1");
    await host.send(widgetMessage("c-2", opened("m-2", lens)));

    const widgets = lease.runtime.runSync(Widgets.Service);
    await lease.runtime.runPromise(
      widgets.messages.pipe(
        Stream.filter((event) => event._tag === "Message"),
        Stream.runHead,
      ),
    );
    expect(docked()).toEqual([]);
  });

  test("removes the dock when the page's connection closes", async () => {
    await connect();
    await holds("rt-1", "m-1");
    await expect.poll(docked).toEqual(['"m-1"']);

    lease.release();
    await expect.poll(docked).toEqual([]);
  });
});
