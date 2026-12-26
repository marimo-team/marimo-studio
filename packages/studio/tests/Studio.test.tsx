import * as Entry from "@marimo-studio/protocol/Entry";
import * as Api from "@marimo-studio/protocol/Workspace";
import * as Problems from "@marimo-team/host-protocol/Problems";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vite-plus/test";

import type { Mounted } from "./shell.tsx";

import * as DockMessages from "../src/DockMessages.ts";
import { editorAt } from "../src/ui/NotebookPane.tsx";
import { build, document, read, view, workspace } from "./fixtures.ts";
import { mount } from "./shell.tsx";

let mounted: Mounted | undefined;
afterEach(async () => {
  await mounted?.dispose();
  mounted = undefined;
});

const open = async (...args: Parameters<typeof mount>) => {
  mounted = await mount(...args);
  return mounted;
};

const report = view({ name: "report", default: true, revision: "sha256:5d2e0c11" });
const draft = view({
  name: "draft",
  etag: "d41",
  default: false,
  provider: "typst",
  revision: null,
});

const launch = (name: string, key: string) => ({
  view: name,
  url: `http://127.0.0.1:9/_studio/open?view=${name}#key=${key}`,
});

/** Answer the preview's launch of `name`. */
const answerLaunch = async (shell: Mounted, name: string, key = "k") => {
  const request = await shell.run(
    shell.server.answer({ kind: "accept", body: launch(name, key) }, "view.launch"),
  );
  expect(request).toMatchObject({ operation: "view.launch", params: { view: name } });
  return request;
};

describe("views", () => {
  test("lists every view with its provider, default flag, build, and revision", async () => {
    const shell = await open({
      views: [report, draft],
      builds: [build({ id: "b-9", view: "draft" })],
    });
    await answerLaunch(shell, "report");
    expect(await screen.findByLabelText("Switch view: report")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Switch view: report"));
    const list = screen.getByRole("group", { name: "Views" });
    const current = within(list).getByRole("button", { name: "report, default" });
    expect(current).toHaveAttribute("aria-current", "page");
    expect(current).toHaveAccessibleDescription("vanilla Not built sha256:5d2e0c11");
    expect(within(list).getByRole("button", { name: "draft" })).toHaveAccessibleDescription(
      "typst Build failed Not published",
    );
  });

  test("opens a frame when it announces the revision Studio requested", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    const frame = await screen.findByTitle<HTMLIFrameElement>("report view");
    const announce = (revision: string | null) =>
      fireEvent(
        window,
        new MessageEvent("message", {
          source: frame.contentWindow,
          origin: new URL(frame.src).origin,
          data: { type: Entry.VIEW_SHOWN, view: report.name, revision },
        }),
      );

    const posted = vi.spyOn(frame.contentWindow ?? window, "postMessage");

    announce("sha256:other");
    expect(screen.getByText("Preparing preview")).toBeVisible();
    expect(posted).not.toHaveBeenCalled();
    announce(report.revision);
    await waitFor(() => expect(screen.queryByText("Preparing preview")).toBeNull());
    expect(frame).toBeVisible();
    // The page saves its scroll position once the shell says its frame is on screen.
    expect(posted).toHaveBeenCalledWith({ type: Entry.FRAME_SHOWN }, new URL(frame.src).origin);
  });

  test("a control sent from Preview marks the Notebook pane behind until it reloads", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    const frame = await screen.findByTitle<HTMLIFrameElement>("report view");
    const notebookFrame = () => globalThis.document.querySelector('iframe[title="Notebook"]');
    const editor = notebookFrame();
    expect(editor).not.toBeNull();
    expect(screen.queryByRole("button", { name: "Reload notebook" })).toBeNull();

    fireEvent(
      window,
      new MessageEvent("message", {
        source: frame.contentWindow,
        origin: new URL(frame.src).origin,
        data: { type: Entry.CONTROLS_SENT },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Reload notebook" }));

    expect(screen.queryByRole("button", { name: "Reload notebook" })).toBeNull();
    expect(notebookFrame()).not.toBe(editor);
  });

  test("switching views opens the chosen view with a launch of its own", async () => {
    const shell = await open({
      views: [report, view({ name: "summary", etag: "s1", default: false })],
    });
    await answerLaunch(shell, "report", "first");
    expect(await screen.findByTitle("report view")).toHaveAttribute(
      "src",
      expect.stringContaining("#key=first"),
    );
    fireEvent.click(screen.getByLabelText("Switch view: report"));
    fireEvent.click(screen.getByRole("button", { name: "summary" }));
    const request = await answerLaunch(shell, "summary", "second");
    expect(request.ifMatch).toBe("s1");
    expect(await screen.findByTitle("summary view")).toHaveAttribute(
      "src",
      expect.stringContaining("view=summary#key=second"),
    );
    expect(screen.queryByTitle("report view")).toBeNull();
  });

  test("makes a view the default against the etag it was listed with", async () => {
    const shell = await open({ views: [report, draft] });
    await answerLaunch(shell, "report");
    fireEvent.click(await screen.findByLabelText("Switch view: report"));
    fireEvent.click(screen.getByRole("button", { name: "Make draft the default view" }));
    const request = await shell.run(
      shell.server.answer({ kind: "accept", body: view({ name: "draft", default: true }) }),
    );
    expect(request).toMatchObject({
      operation: "view.update",
      params: { view: "draft" },
      ifMatch: "d41",
      payload: { default: true },
    });
  });

  test("offers to continue from the current state when the view changed", async () => {
    const shell = await open({ views: [report, draft] });
    await answerLaunch(shell, "report");
    fireEvent.click(await screen.findByLabelText("Switch view: report"));
    fireEvent.click(screen.getByRole("button", { name: "Make draft the default view" }));
    const current = view({ name: "draft", etag: "d42", default: false, provider: "typst" });
    await shell.run(
      shell.server.answer({
        kind: "reject",
        problem: Api.ViewChangedProblem.make({ view: current, detail: "View draft changed" }),
      }),
    );
    expect(await screen.findByText("This view changed since you opened it.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Continue from the current state" }));
    const retried = await shell.run(
      shell.server.answer({ kind: "accept", body: { ...current, default: true } }),
    );
    expect(retried).toMatchObject({
      operation: "view.update",
      ifMatch: "d42",
      payload: { default: true },
    });
    await waitFor(() =>
      expect(screen.queryByText("This view changed since you opened it.")).toBeNull(),
    );
  });

  test("a new default view moves nobody who is looking at a view", async () => {
    const shell = await open({
      workspace: workspace({ default_view: "report" }),
      views: [report, view({ name: "draft", etag: "d41", default: false })],
    });
    await answerLaunch(shell, "report");
    expect(await screen.findByLabelText("Switch view: report")).toBeInTheDocument();
    await act(() =>
      shell.run(
        shell.server.send(
          {
            event: "workspace",
            id: "c-2",
            data: { workspace: workspace({ default_view: "draft" }) },
          },
          { event: "view", id: "c-3", data: { view: { ...report, default: false } } },
          { event: "view", id: "c-4", data: { view: view({ name: "draft", default: true }) } },
        ),
      ),
    );
    expect(screen.getByLabelText("Switch view: report")).toBeInTheDocument();
    expect(await shell.run(shell.server.waiting)).toEqual([]);
  });

  test("renames the shown view and keeps showing it under its new name", async () => {
    const shell = await open({ views: [report, draft] });
    await answerLaunch(shell, "report");
    fireEvent.click(await screen.findByLabelText("Switch view: report"));
    fireEvent.click(screen.getByRole("button", { name: "Rename report view" }));
    const input = screen.getByRole("textbox", { name: "New name" });
    fireEvent.change(input, { target: { value: "summary" } });
    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    const request = await shell.run(
      shell.server.answer({ kind: "accept", body: view({ name: "summary", default: true }) }),
    );
    expect(request).toMatchObject({
      operation: "view.update",
      params: { view: "report" },
      ifMatch: "a41b7c",
      payload: { name: "summary" },
    });
    await act(() =>
      shell.run(
        shell.server.send(
          { event: "view.removed", id: "c-2", data: { id: "report" } },
          { event: "view", id: "c-3", data: { view: view({ name: "summary", default: true }) } },
        ),
      ),
    );
    await answerLaunch(shell, "summary");
    expect(await screen.findByLabelText("Switch view: summary")).toBeInTheDocument();
  });

  test("removes a view after the author confirms", async () => {
    const shell = await open({ views: [report, draft] });
    await answerLaunch(shell, "report");
    fireEvent.click(await screen.findByLabelText("Switch view: report"));
    fireEvent.click(screen.getByRole("button", { name: "Remove draft view" }));
    expect(screen.getByText(/permanently deletes the/)).toHaveTextContent("draft");
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    const request = await shell.run(shell.server.answer({ kind: "accept" }));
    expect(request).toMatchObject({
      operation: "view.delete",
      params: { view: "draft" },
      ifMatch: "d41",
    });
  });

  test("offers removal only while the notebook has another view", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    fireEvent.click(await screen.findByLabelText("Switch view: report"));
    expect(screen.queryByRole("button", { name: "Remove report view" })).toBeNull();
  });
});

describe("new views", () => {
  test("creates a view from a starter against the workspace etag", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    fireEvent.click(await screen.findByLabelText("Switch view: report"));
    fireEvent.click(screen.getByRole("button", { name: "New view" }));
    await shell.run(
      shell.server.answer({ kind: "accept", body: read(Api.StarterList, "starter-list.json") }),
    );
    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), { target: { value: "sales" } });
    fireEvent.click(screen.getByRole("switch", { name: "Dark" }));
    fireEvent.click(screen.getByRole("button", { name: "Create view" }));
    const request = await shell.run(
      shell.server.answer({ kind: "accept", body: view({ name: "sales", default: false }) }),
    );
    expect(request).toMatchObject({
      operation: "view.create",
      ifMatch: workspace().etag,
      payload: {
        name: "sales",
        starter: "vanilla:default",
        settings: { dark: true },
        default: false,
      },
    });
  });

  test("the Add view button opens the New view dialog", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    fireEvent.click(await screen.findByRole("button", { name: "Add view" }));
    const request = await shell.run(
      shell.server.answer({ kind: "accept", body: read(Api.StarterList, "starter-list.json") }),
    );
    expect(request.operation).toBe("starter.list");
    expect(await screen.findByRole("dialog", { name: "New view" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create view" })).toBeInTheDocument();
  });

  test("a notebook without views offers to add its first view", async () => {
    const shell = await open({ workspace: workspace({ editor: null }), views: [] });
    const main = await screen.findByRole("main");
    expect(within(main).getByRole("heading", { name: "Create your first view" })).toBeVisible();
    fireEvent.click(within(main).getByRole("button", { name: "Add view" }));
    await shell.run(
      shell.server.answer({ kind: "accept", body: read(Api.StarterList, "starter-list.json") }),
    );
    expect(await screen.findByRole("switch", { name: "Default view" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Create view" }));
    const request = await shell.run(
      shell.server.answer({ kind: "accept", body: view({ name: "dashboard" }) }),
    );
    expect(request.payload).toMatchObject({ name: "dashboard", default: true });
  });
});

describe("dock", () => {
  const sendTheme = (source: MessageEventSource | null) =>
    act(() => {
      globalThis.dispatchEvent(
        new MessageEvent("message", { data: { type: DockMessages.THEME, theme: "dark" }, source }),
      );
    });

  test("a control sent from Preview offers to reload the editor until it is dismissed", async () => {
    const shell = await open({ workspace: workspace({ editor: null }), views: [report] });
    await answerLaunch(shell, "report");
    sendTheme(globalThis.parent);
    const frame = await screen.findByTitle<HTMLIFrameElement>("report view");
    const move = () =>
      fireEvent(
        window,
        new MessageEvent("message", {
          source: frame.contentWindow,
          origin: new URL(frame.src).origin,
          data: { type: Entry.CONTROLS_SENT },
        }),
      );
    move();
    const post = vi.spyOn(globalThis.parent, "postMessage");
    fireEvent.click(await screen.findByRole("button", { name: "Reload editor" }));
    expect(post).toHaveBeenCalledWith({ type: DockMessages.RELOAD_EDITOR }, "*");
    post.mockRestore();

    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    move();
    expect(screen.queryByRole("button", { name: "Reload editor" })).toBeNull();
  });

  test("the dock supplies the theme and gets Close in the shell toolbar", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    sendTheme(null);
    expect(screen.queryByRole("button", { name: "Close Studio" })).toBeNull();

    sendTheme(globalThis.parent);
    expect(globalThis.document.querySelector(".studio")).toHaveAttribute("data-theme", "dark");
    const post = vi.spyOn(globalThis.parent, "postMessage");
    const header = screen.getByRole("banner", { name: "Studio" });
    fireEvent.click(within(header).getByRole("button", { name: "Close Studio" }));
    expect(post).toHaveBeenCalledWith({ type: DockMessages.CLOSE }, "*");
    post.mockRestore();
  });

  test("Escape leaves the panel open, as it does marimo's own", async () => {
    await open({ workspace: workspace({ editor: null }), views: [] });
    sendTheme(globalThis.parent);
    const post = vi.spyOn(globalThis.parent, "postMessage");
    fireEvent.keyDown(await screen.findByRole("button", { name: "Add view" }), { key: "Escape" });
    expect(post).not.toHaveBeenCalledWith({ type: DockMessages.CLOSE }, "*");
    post.mockRestore();
  });
});

describe("notebook", () => {
  const editor = "http://127.0.0.1:2718/?access_token=t";

  test("frames marimo's editor beside the preview when the workspace links it", async () => {
    const shell = await open({ workspace: workspace({ editor }), views: [report] });
    await answerLaunch(shell, "report");
    const notebook = await screen.findByRole("region", { name: "Notebook" });
    // The test document is at http://localhost:3000, so the editor's frame stays on its site.
    expect(within(notebook).getByTitle("Notebook")).toHaveAttribute(
      "src",
      "http://localhost:2718/?access_token=t",
    );
    expect(screen.getByRole("region", { name: "Preview" })).toBeVisible();
  });

  test("links the editor at the loopback name the shell was reached at", () => {
    expect(editorAt(editor, "localhost")).toBe("http://localhost:2718/?access_token=t");
    expect(editorAt("http://localhost:2718/?access_token=t", "127.0.0.1")).toBe(editor);
    expect(editorAt(editor, "127.0.0.1")).toBe(editor);
    expect(editorAt("https://notebooks.example.com/edit?access_token=t", "localhost")).toBe(
      "https://notebooks.example.com/edit?access_token=t",
    );
    expect(editorAt(editor, "studio.example.com")).toBe(editor);
  });

  test("shows no Notebook for a workspace without an editor", async () => {
    const shell = await open({ workspace: workspace({ editor: null }), views: [report] });
    await answerLaunch(shell, "report");
    expect(await screen.findByRole("region", { name: "Preview" })).toBeVisible();
    expect(screen.queryByTitle("Notebook")).toBeNull();
    expect(screen.getByRole("region", { name: "Code" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Notebook/ })).toBeNull();
  });

  test("choosing Preview while Results covers a narrow window shows Preview", async () => {
    const measure = Element.prototype.getBoundingClientRect;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function measured(
      this: Element,
    ) {
      return this.classList.contains("studio-workspace")
        ? DOMRect.fromRect({ width: 420, height: 760 })
        : measure.call(this);
    });
    const { matchMedia } = globalThis;
    vi.stubGlobal("matchMedia", (query: string) =>
      Object.assign(matchMedia(query), { matches: query === "(max-width: 680px)" }),
    );
    await open({ views: [report] });
    const button = (name: string) => screen.getByRole("button", { name });
    fireEvent.click(await screen.findByRole("button", { name: "Preview" }));
    expect(button("Preview")).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(button("Results"));
    expect(button("Preview")).toHaveAttribute("aria-pressed", "false");
    expect(button("Preview")).toBeEnabled();

    fireEvent.click(button("Preview"));
    expect(button("Preview")).toHaveAttribute("aria-pressed", "true");
    expect(button("Code")).toHaveAttribute("aria-pressed", "false");
    expect(button("Results")).toHaveAttribute("aria-expanded", "false");
  });

  test("keeps the editor's frame while the layout hides and shows it", async () => {
    const shell = await open({ workspace: workspace({ editor }), views: [report] });
    await answerLaunch(shell, "report");
    const frame = within(await screen.findByRole("region", { name: "Notebook" })).getByTitle(
      "Notebook",
    );
    const notebook = screen.getByRole("button", { name: "Notebook", pressed: true });
    const preview = screen.getByTitle("report view");
    fireEvent.click(notebook);
    expect(screen.queryByRole("region", { name: "Notebook" })).toBeNull();
    expect(screen.getByRole("button", { name: "Preview", pressed: true })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Code", pressed: false }));
    expect(screen.getByRole("region", { name: "Code" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    fireEvent.click(notebook);
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(screen.getByTitle("report view")).toBe(preview);
    const shown = await screen.findByRole("region", { name: "Notebook" });
    expect(within(shown).getByTitle("Notebook")).toBe(frame);
  });

  test("a notebook without views shows its editor beside Add view", async () => {
    await open({ workspace: workspace({ editor }), views: [] });
    const notebook = await screen.findByRole("region", { name: "Notebook" });
    expect(within(notebook).getByTitle("Notebook")).toHaveAttribute(
      "src",
      "http://localhost:2718/?access_token=t",
    );
    expect(screen.getByRole("button", { name: "Add view" })).toBeInTheDocument();
  });

  test("keeps the editor's frame when the first view appears and the last one goes", async () => {
    const shell = await open({ workspace: workspace({ editor }), views: [] });
    const frame = within(await screen.findByRole("region", { name: "Notebook" })).getByTitle(
      "Notebook",
    );
    // A browser unloads a frame's page whenever the frame leaves the document.
    const left: Array<Node> = [];
    const collect = (records: ReadonlyArray<MutationRecord>) => {
      for (const record of records) {
        left.push(...[...record.removedNodes].filter((node) => node.contains(frame)));
      }
    };
    const removals = new MutationObserver(collect);
    removals.observe(document_.body, { childList: true, subtree: true });
    await act(() =>
      shell.run(shell.server.send({ event: "view", id: "c-2", data: { view: report } })),
    );
    await answerLaunch(shell, "report");
    expect(await screen.findByLabelText("Switch view: report")).toBeInTheDocument();
    await act(() =>
      shell.run(shell.server.send({ event: "view.removed", id: "c-3", data: { id: "report" } })),
    );
    expect(await screen.findByRole("button", { name: "Add view" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Switch view: report")).toBeNull();
    collect(removals.takeRecords());
    removals.disconnect();
    expect(left).toEqual([]);
    expect(screen.getByTitle("Notebook")).toBe(frame);
  });
});

describe("connection", () => {
  const ended = (detail: string) => Problems.UnauthorizedProblem.make({ detail });

  test("keeps the last state while it reconnects", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    await act(() => shell.run(shell.server.drop));
    expect(await screen.findByText("Reconnecting to Studio…")).toBeInTheDocument();
    expect(screen.getByLabelText("Switch view: report")).toBeInTheDocument();
    expect(document_.documentElement.dataset.marimoStudioState).toBe("reconnecting");
  });

  test("explains how to open Studio again when the session ends", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    await act(async () => {
      await shell.run(shell.server.refuseWith(ended("Run marimo-studio open in your terminal.")));
      await shell.run(shell.server.drop);
    });
    expect(
      await screen.findByText("Your Studio session ended", {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("marimo-studio open");
    expect(screen.queryByRole("button", { name: "Reload editor" })).toBeNull();
  });

  test("leads back to marimo's editor when the sign-in there ended", async () => {
    const shell = await open({ views: [report] });
    await answerLaunch(shell, "report");
    act(() => {
      globalThis.dispatchEvent(
        new MessageEvent("message", {
          data: { type: DockMessages.THEME, theme: "dark" },
          source: globalThis.parent,
        }),
      );
    });
    await act(async () => {
      await shell.run(shell.server.refuseWith(ended("Reload marimo's editor to sign in again.")));
      await shell.run(shell.server.drop);
    });
    const alert = await screen.findByRole("alert", {}, { timeout: 3000 });
    expect(alert).toHaveTextContent("Reload marimo's editor to sign in again.");
    expect(alert).not.toHaveTextContent("marimo-studio open");
    const post = vi.spyOn(globalThis.parent, "postMessage");
    fireEvent.click(within(alert).getByRole("button", { name: "Reload editor" }));
    expect(post).toHaveBeenCalledWith({ type: DockMessages.RELOAD_EDITOR }, "*");
    post.mockRestore();
  });
});

describe("builds", () => {
  test("a view whose first build failed shows its diagnostics instead of a preview", async () => {
    await open({
      views: [view({ revision: null })],
      builds: [build()],
    });
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The view could not build");
    expect(alert).toHaveTextContent("index.html: <marimo-cell> names no cell");
    expect(
      within(alert).getByRole("button", { name: "Open index.html:2:1 in Source" }),
    ).toBeInTheDocument();
    expect(screen.queryByTitle("report view")).toBeNull();
  });

  test("a view whose folder was removed says so and how to bring it back", async () => {
    const removed = build({
      state: {
        status: "completed",
        completed_at: "2026-11-23T12:01:01Z",
        outcome: { kind: "failed" },
        diagnostics: [
          {
            code: "view-project-missing",
            severity: "error",
            message: "View 'report' has no project folder. studio/sales/report was removed.",
            hint: "Run `marimo-studio view create report` to start the view again.",
            source: null,
          },
        ],
      },
    });
    const shell = await open({ views: [report, draft], builds: [removed] });
    await answerLaunch(shell, "report");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The view's folder was removed");
    expect(alert).toHaveTextContent("marimo-studio view create report");
    expect(alert).not.toHaveTextContent("could not reach");
    fireEvent.click(screen.getByLabelText("Switch view: report"));
    const list = screen.getByRole("group", { name: "Views" });
    expect(
      within(list).getByRole("button", { name: "report, default" }),
    ).toHaveAccessibleDescription("vanilla Removed from disk sha256:5d2e0c11");
  });

  test("a failed build keeps the last preview and opens the document it names in Source", async () => {
    const shell = await open({
      views: [report],
      documents: [
        document({ id: "report/view.toml", path: "view.toml", language: "toml" }),
        document({ id: "report/index.html", path: "index.html" }),
      ],
      builds: [build()],
    });
    await answerLaunch(shell, "report");
    expect(await screen.findByTitle("report view")).toBeInTheDocument();
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The latest build failed");
    fireEvent.click(within(alert).getByRole("button", { name: "Open index.html:2:1 in Source" }));
    expect(await screen.findByRole("tab", { name: "index.html" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("tab", { name: "index.html" })).toHaveAccessibleDescription(
      "Error: index.html: <marimo-cell> names no cell",
    );
    const read_ = await shell.run(
      shell.server.answer(
        { kind: "accept", body: { ...document(), content: "<h1>Sales</h1>" } },
        "document.read",
      ),
    );
    expect(read_).toMatchObject({ operation: "document.read", params: { path: "index.html" } });
  });
});

const document_ = globalThis.document;
