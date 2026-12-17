import type * as Api from "@marimo-studio/protocol/Workspace";

import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vite-plus/test";

import type { Mounted } from "./shell.tsx";

import { mount } from "./shell.tsx";

let shell: Mounted;
afterEach(async () => {
  vi.unstubAllGlobals();
  await shell?.dispose();
});

const open = async (body: typeof Api.SourceList.Type) => {
  shell = await mount();
  fireEvent.click(await screen.findByRole("button", { name: "Sources" }));
  await shell.run(shell.server.answer({ kind: "accept", body }, "source.list"));
};

test("opens the selected source's editor in a separate tab", async () => {
  const notebook = {
    path: null,
    target: null,
    status: "connected",
    views: [],
    items: [],
  } as const;
  await open({
    sources: [
      { ...notebook, alias: "lab", editor: "/editor/lab-key" },
      { ...notebook, alias: "survey", editor: "/editor/survey-key" },
      { ...notebook, alias: "remote", editor: null },
    ],
    available: [],
  });
  const link = await screen.findByRole("link", { name: "Open survey in marimo" });
  expect(link).toHaveAttribute("href", "/editor/survey-key");
  expect(link).toHaveAttribute("target", "_blank");
  expect(screen.queryByRole("link", { name: "Open remote in marimo" })).toBeNull();
});

test("the picker distinguishes matching filenames by folder", async () => {
  const target = { host_id: "a", name: "analysis.py", notebook_id: "analysis" };
  await open({
    sources: [],
    available: [
      { ...target, path: "/tmp/session/west/analysis.py" },
      { ...target, host_id: "b", path: "/tmp/session/east/analysis.py" },
      { ...target, notebook_id: "summary", path: "/tmp/session/summary.py" },
    ],
  });
  fireEvent.click(await screen.findByRole("button", { name: "Add source" }));
  expect(await screen.findByRole("button", { name: "summary.py" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "analysis.py east" }));
  expect(screen.getByLabelText("Source name")).toHaveValue("analysis");
  fireEvent.click(screen.getByRole("button", { name: "Inspect notebook" }));
  const request = await shell.run(shell.server.received((req) => req.operation === "source.add"));
  expect(request.payload).toEqual({ alias: "analysis", host_id: "b", notebook_id: "analysis" });
});

test("returns to the picker if the selected notebook disappears during refresh", async () => {
  const target = { host_id: "a", name: "analysis.py", notebook_id: "analysis", path: null };
  await open({ sources: [], available: [target] });
  fireEvent.click(await screen.findByRole("button", { name: "Add source" }));
  fireEvent.click(await screen.findByRole("button", { name: "analysis.py" }));
  expect(screen.getByRole("button", { name: "Inspect notebook" })).toBeInTheDocument();

  const replacement = { ...target, host_id: "b" };
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { sources: [], available: [replacement] } },
      "source.list",
    ),
  );
  expect(await screen.findByRole("button", { name: "analysis.py" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Inspect notebook" })).toBeNull();
});

const inventory = {
  sources: [
    {
      alias: "lab",
      path: null,
      target: null,
      editor: null,
      status: "connected",
      views: [],
      items: [
        { kind: "variable", name: "expected_heads", preview: "7", status: "ready" },
        { kind: "cell", name: "probability_chart", preview: "Chart", status: "stale" },
      ],
    },
  ],
  available: [],
} as const;

test("source headers show the filename when it differs from the source name", async () => {
  const notebook = inventory.sources[0];
  await open({
    sources: [
      { ...notebook, alias: "theory", path: "/course/theory.py" },
      { ...notebook, alias: "lab", path: "/course/experiment.py" },
    ],
    available: [],
  });
  expect((await screen.findByTitle("/course/theory.py")).textContent).toBe("theory");
  expect(screen.getByTitle("/course/experiment.py")).toHaveTextContent("experiment.py");
});

test("clicking a result copies its source and name while hovering just previews it", async () => {
  const writeText = vi.fn<Clipboard["writeText"]>().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  await open(inventory);
  const variable = await screen.findByRole("button", { name: /lab variable expected_heads/ });
  const cell = screen.getByRole("button", { name: /lab cell probability_chart/ });
  fireEvent.mouseEnter(variable);
  expect(screen.getByRole("region", { name: "Result preview" })).toHaveTextContent("7");
  expect(writeText).not.toHaveBeenCalled();
  fireEvent.click(variable);
  expect(await within(variable).findByText("Copied")).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledWith('<span mo-source="lab" mo-value="expected_heads"></span>');
  fireEvent.mouseEnter(cell);
  expect(screen.getByRole("region", { name: "Result preview" })).toHaveTextContent("Chart");
  fireEvent.click(cell);
  expect(await within(cell).findByText("Copied")).toBeInTheDocument();
  expect(writeText).toHaveBeenLastCalledWith(
    '<marimo-cell source="lab" name="probability_chart"></marimo-cell>',
  );
});

test("a denied clipboard write leaves selectable HTML by the item", async () => {
  vi.stubGlobal("navigator", {
    clipboard: {
      writeText: vi.fn<Clipboard["writeText"]>().mockRejectedValue(new Error("Denied")),
    },
  });
  await open(inventory);
  fireEvent.click(await screen.findByRole("button", { name: /lab cell probability_chart/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    '<marimo-cell source="lab" name="probability_chart"></marimo-cell>',
  );
});
