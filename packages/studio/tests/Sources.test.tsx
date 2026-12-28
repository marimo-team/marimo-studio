import type * as Api from "@marimo-studio/protocol/Workspace";

import * as Entry from "@marimo-studio/protocol/Entry";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vite-plus/test";

import type { Mounted } from "./shell.tsx";

import { mount } from "./shell.tsx";

let shell: Mounted;
afterEach(async () => {
  vi.unstubAllGlobals();
  await shell?.dispose();
});

/** A host on this machine opens its editor itself. */
const here = { kind: "accept", body: { url: null } } as const;
const live = { results: "live", editor: "closed", reason: null, limits: null } as const;

const html: typeof Api.Snippets.Type = {
  view: "report",
  variable: '<span mo-value="$name"></span>',
  cell: '<marimo-cell name="$name"></marimo-cell>',
};

const open = async (
  results: Omit<typeof Api.SourceList.Type, "snippets">,
  snippets: ReadonlyArray<typeof Api.Snippets.Type> = [html],
) => {
  const body = { ...results, snippets };
  shell = await mount();
  fireEvent.click(await screen.findByRole("button", { name: "Results" }));
  await shell.run(shell.server.answer({ kind: "accept", body }, "source.list"));
};

test("opens a notebook in marimo through its host", async () => {
  const notebook = {
    path: null,
    running: null,
    status: "connected",
    ...live,
    views: [],
    items: [],
  } as const;
  await open({
    sources: [
      { ...notebook, name: "lab" },
      { ...notebook, name: "survey", editor: "open" },
      { ...notebook, name: "remote", editor: "unavailable" },
    ],
    available: [],
    unanswered: [],
  });
  fireEvent.click(await screen.findByRole("button", { name: "Open lab in marimo" }));
  const asked = await shell.run(shell.server.answer(here, "source.open"));
  expect(asked.payload).toEqual({ name: "lab" });
  // A second tab of a notebook that is open would only watch the first.
  expect(screen.queryByRole("button", { name: "Open survey in marimo" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Open remote in marimo" })).toBeNull();
});

test("the picker distinguishes matching filenames by folder", async () => {
  const notebook = { name: "analysis.py", saved: false };
  await open({
    sources: [],
    available: [
      { ...notebook, attach: "a/analysis", path: "/tmp/session/west/analysis.py" },
      { ...notebook, attach: "b/analysis", path: "/tmp/session/east/analysis.py" },
      { ...notebook, attach: "a/summary", path: "/tmp/session/summary.py" },
    ],
    unanswered: [],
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

test("the picker says why a host the workspace names lists nothing", async () => {
  const reason = "Host 'hub' refused Studio's token. Check the one in HUB_TOKEN.";
  await open({ sources: [], available: [], unanswered: [{ name: "hub", reason }] });
  fireEvent.click(await screen.findByRole("button", { name: "Add notebook" }));
  expect(await screen.findByText(reason)).toHaveAttribute("role", "alert");
  expect(screen.queryByText(/Open another notebook in marimo/)).toBeNull();
});

test("returns to the picker if the selected notebook disappears during refresh", async () => {
  const notebook = { attach: "a/analysis", name: "analysis.py", path: null, saved: true };
  await open({ sources: [], available: [notebook], unanswered: [] });
  fireEvent.click(await screen.findByRole("button", { name: "Add notebook" }));
  fireEvent.click(await screen.findByRole("button", { name: "analysis.py" }));
  expect(screen.getByLabelText("Name")).toBeInTheDocument();
  expect(screen.queryByText(/next time you open Studio/)).toBeNull();

  await shell.run(
    shell.server.answer(
      {
        kind: "accept",
        body: {
          sources: [],
          snippets: [],
          available: [{ ...notebook, attach: "b/analysis" }],
          unanswered: [],
        },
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
      status: "connected",
      ...live,
      views: [],
      items: [
        { kind: "variable", name: "expected_heads", preview: "7", status: "ready" },
        { kind: "cell", name: "probability_chart", preview: "Chart", status: "stale" },
      ],
    },
  ],
  available: [],
  unanswered: [],
} as const;

const one = inventory.sources[0];

test("notebook headings show the filename when it differs from the name", async () => {
  await open({
    sources: [
      { ...one, name: "theory", path: "/course/theory.py" },
      { ...one, name: "lab", path: "/course/experiment.py" },
    ],
    available: [],
    unanswered: [],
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
    unanswered: [],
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
    unanswered: [],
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
    unanswered: [],
  });
  fireEvent.click(await screen.findByRole("button", { name: /^theory variable/ }));
  expect(writeText).toHaveBeenLastCalledWith('<span mo-value="expected_heads"></span>');
  fireEvent.click(screen.getByRole("button", { name: /^lab variable/ }));
  expect(writeText).toHaveBeenLastCalledWith('<span mo-value="lab:expected_heads"></span>');
});

test("the view's provider decides what a result copies", async () => {
  const writeText = clipboard();
  await open(
    {
      ...inventory,
      sources: [
        { ...one, name: null, path: "/work/analysis.py", views: ["report"] },
        { ...one, name: "lab", views: ["report"] },
      ],
    },
    [{ view: "report", variable: '#marimo_value("$name")', cell: '#marimo_cell("$name")' }],
  );
  fireEvent.click(await screen.findByRole("button", { name: /^lab variable .* Copy$/ }));
  expect(writeText).toHaveBeenLastCalledWith('#marimo_value("lab:expected_heads")');
  fireEvent.click(screen.getByRole("button", { name: /^lab cell .* Copy$/ }));
  expect(writeText).toHaveBeenLastCalledWith('#marimo_cell("lab:probability_chart")');
});

test("a view whose provider is missing previews results without copying them", async () => {
  const writeText = clipboard();
  await open({ ...inventory, sources: [{ ...one, name: null }] }, []);
  const variable = await screen.findByRole("button", { name: /^variable expected_heads/ });
  expect(within(variable).getByText("Copy")).not.toBeVisible();
  fireEvent.click(variable);
  expect(screen.getByRole("region", { name: "Result preview" })).toHaveTextContent("7");
  expect(writeText).not.toHaveBeenCalled();
});

test("a denied clipboard write leaves selectable text by the item", async () => {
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

const lab = {
  ...inventory.sources[0],
  results: "none",
  items: [{ kind: "cell", name: "probability_chart", preview: "", status: "unrun" }],
} as const;
const list = (source: Partial<typeof Api.NotebookSource.Type>) => ({
  sources: [{ ...lab, ...source }],
  snippets: [],
  available: [],
  unanswered: [],
});

const ran = "This notebook has not run.";
const stopped = "This notebook has stopped.";

test.each([
  [{}, ran, true],
  [{ editor: "open" }, `${ran} Run it in the marimo tab you have open.`, false],
  [{ editor: "here" }, ran, false],
  [{ editor: "unavailable" }, `${ran} Run it in marimo.`, false],
  [{ results: "saved" }, stopped, true],
  [{ results: "running" }, "Running…", false],
  [{ status: "offline" }, "This notebook is not open in marimo.", false],
  [
    { status: "offline", reason: "Host 'hub' refused Studio's token." },
    "Host 'hub' refused Studio's token.",
    false,
  ],
  [
    { results: "live", limits: "Pages cannot change controls." },
    "Pages cannot change controls.",
    false,
  ],
] as const)("a notebook with %o leads to marimo", async (source, text, opens) => {
  await open(list(source));
  expect(await screen.findByText(text)).toBeInTheDocument();
  expect(screen.queryAllByRole("button", { name: "Open in marimo" })).toHaveLength(opens ? 1 : 0);
});

test("a host that refuses to open the notebook says why", async () => {
  await open(list({}));
  fireEvent.click(await screen.findByRole("button", { name: "Open in marimo" }));
  const problem = Problems.ConflictProblem.make({ detail: "This notebook is not running." });
  await shell.run(shell.server.answer({ kind: "reject", problem }, "source.open"));
  expect(await screen.findByText("This notebook is not running.")).toHaveAttribute("role", "alert");
  expect(screen.getByRole("button", { name: "Open in marimo" })).toBeEnabled();
});

test("the author's browser opens the page of a host on another machine", async () => {
  const page = "https://hub.example.com/notebooks/coins";
  const opened = vi.spyOn(window, "open").mockReturnValue(null);
  await open(list({}));
  fireEvent.click(await screen.findByRole("button", { name: "Open in marimo" }));
  await shell.run(shell.server.answer({ kind: "accept", body: { url: page } }, "source.open"));
  await vi.waitFor(() => expect(opened).toHaveBeenCalledWith(page, "_blank", "noopener"));
});

const preview = async () => {
  shell = await mount();
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { view: "report", url: "http://127.0.0.1:9/#key=k" } },
      "view.launch",
    ),
  );
  // The page reports that it opened.
  const frame = await screen.findByTitle<HTMLIFrameElement>("report view");
  fireEvent(
    window,
    new MessageEvent("message", {
      source: frame.contentWindow,
      origin: new URL(frame.src).origin,
      data: { type: Entry.VIEW_SHOWN, view: "report", revision: frame.dataset.previewRevision },
    }),
  );
};

const answer = (source: Partial<typeof Api.NotebookSource.Type>) =>
  shell.run(
    shell.server.answer(
      {
        kind: "accept",
        body: list({ name: null, path: "/work/analysis.py", views: ["report"], ...source }),
      },
      "source.list",
    ),
  );

test("the preview leads to marimo until the notebook runs there", async () => {
  await preview();
  await answer({});
  expect(await screen.findByText(ran)).toBeInTheDocument();

  // The open panel offers the same action in its place.
  fireEvent.click(screen.getByRole("button", { name: "Results" }));
  await answer({});
  expect(await screen.findAllByRole("button", { name: "Open in marimo" })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Close results" }));
  await answer({});

  fireEvent.click(await screen.findByRole("button", { name: "Open in marimo" }));
  await shell.run(shell.server.answer(here, "source.open"));
  fireEvent.focus(window);
  await answer({ results: "live", editor: "open" });
  await vi.waitFor(() => expect(screen.queryByText(ran)).toBeNull());
  expect(screen.queryByRole("button", { name: "Open in marimo" })).toBeNull();
});

test("the preview says when marimo no longer serves the notebook", async () => {
  await preview();
  await answer({ results: "live" });
  fireEvent.focus(window);
  await answer({ status: "offline", results: "none", editor: "unavailable" });
  expect(await screen.findByText("This notebook is not open in marimo.")).toBeInTheDocument();
  fireEvent.focus(window);
  await answer({ results: "running" });
  await vi.waitFor(() =>
    expect(screen.queryByText("This notebook is not open in marimo.")).toBeNull(),
  );
  expect(screen.queryByText("Running…")).toBeNull();
});

test("the preview names each notebook that waits once a view reads several", async () => {
  await preview();
  const read = { ...lab, views: ["report"] };
  const body = {
    sources: [
      { ...read, name: "theory" },
      { ...read, editor: "open" as const },
    ],
    snippets: [],
    available: [],
    unanswered: [],
  };
  await shell.run(shell.server.answer({ kind: "accept", body }, "source.list"));
  expect(await screen.findByText("theory has not run.")).toBeInTheDocument();
  expect(
    screen.getByText("lab has not run. Run it in the marimo tab you have open."),
  ).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Open in marimo" })).toHaveLength(1);
});
