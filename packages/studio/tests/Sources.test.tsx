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
  fireEvent.click(await screen.findByRole("button", { name: "Results" }));
  await shell.run(shell.server.answer({ kind: "accept", body }, "source.list"));
};

test("opens the selected source's editor in a separate tab", async () => {
  const notebook = {
    path: null,
    running: null,
    status: "connected",
    views: [],
    items: [],
  } as const;
  await open({
    sources: [
      { ...notebook, name: "lab", editor: "/editor/lab-key" },
      { ...notebook, name: "survey", editor: "/editor/survey-key" },
      { ...notebook, name: "remote", editor: null },
    ],
    available: [],
  });
  const link = await screen.findByRole("link", { name: "Open survey in marimo" });
  expect(link).toHaveAttribute("href", "/editor/survey-key");
  expect(link).toHaveAttribute("target", "_blank");
  expect(screen.queryByRole("link", { name: "Open remote in marimo" })).toBeNull();
});

test("the picker distinguishes matching filenames by folder", async () => {
  const notebook = { name: "analysis.py" };
  await open({
    sources: [],
    available: [
      { ...notebook, attach: "a/analysis", path: "/tmp/session/west/analysis.py" },
      { ...notebook, attach: "b/analysis", path: "/tmp/session/east/analysis.py" },
      { ...notebook, attach: "a/summary", path: "/tmp/session/summary.py" },
    ],
  });
  fireEvent.click(await screen.findByRole("button", { name: "Add notebook" }));
  expect(await screen.findByRole("button", { name: "summary.py" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "analysis.py east" }));
  expect(screen.getByLabelText("Name")).toHaveValue("analysis");
  expect(screen.getByText("analysis:result")).toBeInTheDocument();
  expect(screen.getByText("--attach analysis=b/analysis")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Add notebook" }));
  const request = await shell.run(shell.server.received((req) => req.operation === "source.add"));
  expect(request.payload).toEqual({ name: "analysis", attach: "b/analysis" });
});

test("returns to the picker if the selected notebook disappears during refresh", async () => {
  const notebook = { attach: "a/analysis", name: "analysis.py", path: null };
  await open({ sources: [], available: [notebook] });
  fireEvent.click(await screen.findByRole("button", { name: "Add notebook" }));
  fireEvent.click(await screen.findByRole("button", { name: "analysis.py" }));
  expect(screen.getByLabelText("Name")).toBeInTheDocument();

  await shell.run(
    shell.server.answer(
      {
        kind: "accept",
        body: { sources: [], available: [{ ...notebook, attach: "b/analysis" }] },
      },
      "source.list",
    ),
  );
  expect(await screen.findByRole("button", { name: "analysis.py" })).toBeInTheDocument();
  expect(screen.queryByLabelText("Name")).toBeNull();
});

const inventory = {
  sources: [
    {
      name: "lab",
      path: null,
      running: null,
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

const one = inventory.sources[0];

test("notebook headings show the filename when it differs from the name", async () => {
  await open({
    sources: [
      { ...one, name: "theory", path: "/course/theory.py" },
      { ...one, name: "lab", path: "/course/experiment.py" },
    ],
    available: [],
  });
  expect((await screen.findByTitle("/course/theory.py")).textContent).toBe("theory");
  expect(screen.getByTitle("/course/experiment.py")).toHaveTextContent("experiment.py");
});

const clipboard = () => {
  const writeText = vi.fn<Clipboard["writeText"]>().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  return writeText;
};

test("one notebook shows and copies plain names", async () => {
  const writeText = clipboard();
  await open({
    sources: [{ ...one, name: null, path: "/work/analysis.py", views: ["report"] }],
    available: [],
  });
  const variable = await screen.findByRole("button", { name: /^variable expected_heads/ });
  fireEvent.mouseEnter(variable);
  expect(screen.getByRole("region", { name: "Result preview" })).toHaveTextContent("7");
  expect(writeText).not.toHaveBeenCalled();
  fireEvent.click(variable);
  expect(await within(variable).findByText("Copied")).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledWith('<span mo-value="expected_heads"></span>');
  expect(screen.getByRole("complementary", { name: "Results" })).not.toHaveTextContent(
    "analysis.py",
  );
});

test("a result of a second notebook copies its name", async () => {
  const writeText = clipboard();
  await open({
    sources: [
      { ...one, name: null, path: "/work/analysis.py", views: ["report"] },
      { ...one, name: "lab", path: "/work/lab.py" },
    ],
    available: [],
  });
  fireEvent.click(
    await screen.findByRole("button", { name: /^analysis.py cell probability_chart/ }),
  );
  expect(writeText).toHaveBeenLastCalledWith(
    '<marimo-cell name="probability_chart"></marimo-cell>',
  );
  const cell = screen.getByRole("button", { name: /^lab cell probability_chart/ });
  fireEvent.click(cell);
  expect(writeText).toHaveBeenLastCalledWith(
    '<marimo-cell name="lab:probability_chart"></marimo-cell>',
  );
  expect(screen.getByRole("region", { name: "Result preview" })).toHaveTextContent(
    "lab:probability_chart",
  );
});

test("the only notebook a view reads needs no name on it", async () => {
  const writeText = clipboard();
  await open({
    sources: [
      { ...one, name: "theory", views: ["report"] },
      { ...one, name: "lab", views: [] },
    ],
    available: [],
  });
  fireEvent.click(await screen.findByRole("button", { name: /^theory variable/ }));
  expect(writeText).toHaveBeenLastCalledWith('<span mo-value="expected_heads"></span>');
  fireEvent.click(screen.getByRole("button", { name: /^lab variable/ }));
  expect(writeText).toHaveBeenLastCalledWith('<span mo-value="lab:expected_heads"></span>');
});

test("a denied clipboard write leaves selectable HTML by the item", async () => {
  vi.stubGlobal("navigator", {
    clipboard: {
      writeText: vi.fn<Clipboard["writeText"]>().mockRejectedValue(new Error("Denied")),
    },
  });
  await open(inventory);
  fireEvent.click(await screen.findByRole("button", { name: /^cell probability_chart/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    '<marimo-cell name="probability_chart"></marimo-cell>',
  );
});
