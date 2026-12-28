/**
 * The Code pane keeps what the author typed when another writer changes the
 * document's file: removes it, renames it, or writes it.
 *
 * @module
 */
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { EditorView } from "@uiw/react-codemirror";
import { afterEach, expect, test } from "vite-plus/test";

import type { Mounted } from "./shell.tsx";

import { build, document, view } from "./fixtures.ts";
import { mount } from "./shell.tsx";

let mounted: Mounted | undefined;
afterEach(async () => {
  await mounted?.dispose();
  mounted = undefined;
});

const report = view({ name: "report", default: true, revision: "sha256:5d2e0c11" });
const index = document({ id: "report/index.html", path: "index.html", revision: "sha256:aa01" });
const manifest = document({
  id: "report/view.toml",
  path: "view.toml",
  language: "toml",
  revision: "sha256:bb01",
});

/** The shell on `report` with its source, `text`, open in the Code pane. */
async function opened(text = "<h1>Sales</h1>"): Promise<{ shell: Mounted; editor: EditorView }> {
  const shell = await mount({ views: [report], documents: [manifest, index] });
  mounted = shell;
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { view: "report", url: "http://127.0.0.1:9/_studio/open#key=k" } },
      "view.launch",
    ),
  );
  await shell.run(
    shell.server.answer({ kind: "accept", body: { ...index, content: text } }, "document.read"),
  );
  fireEvent.click(screen.getByRole("button", { name: "Code", pressed: false }));
  const content = await screen.findByLabelText("index.html source");
  const editor = EditorView.findFromDOM(content);
  expect(editor).not.toBeNull();
  return { shell, editor: editor! };
}

/** The author types `text` at the end of the document, or at `from`. */
const type = (editor: EditorView, text: string, from = editor.state.doc.length) => {
  act(() => {
    editor.dispatch({ changes: { from, insert: text }, userEvent: "input.type" });
  });
};

const press = (editor: EditorView, key: "z" | "y") =>
  fireEvent.keyDown(editor.contentDOM, { key, code: `Key${key.toUpperCase()}`, ctrlKey: true });

/** Save the author's edit, then let another writer put `content` on disk. */
const savedThenWritten = async (shell: Mounted, content: string) => {
  await act(() =>
    shell.run(
      shell.server.answer(
        { kind: "accept", body: { ...index, revision: "sha256:aa02" } },
        "document.write",
      ),
    ),
  );
  await act(() =>
    shell.run(
      shell.server.send({
        event: "document",
        data: { document: { ...index, revision: "sha256:ag01" } },
      }),
    ),
  );
  await act(() =>
    shell.run(
      shell.server.answer(
        { kind: "accept", body: { ...index, revision: "sha256:ag01", content } },
        "document.read",
      ),
    ),
  );
};

test.each([
  ["removes", [{ event: "document.removed", data: { id: index.id } }]],
  [
    "renames",
    [
      { event: "document.removed", data: { id: index.id } },
      {
        event: "document",
        data: { document: { ...index, id: "report/page.html", path: "page.html" } },
      },
    ],
  ],
])("a draft keeps its tab when an agent %s its file", async (_, events) => {
  const { shell, editor } = await opened();
  type(editor, "<p>draft</p>");
  await act(() => shell.run(shell.server.send(...events)));

  const tab = await screen.findByRole("tab", { name: "index.html" });
  await waitFor(() => expect(tab).toHaveAccessibleDescription("Removed from disk"));
  expect(tab).toHaveAttribute("aria-selected", "true");
  expect(screen.getByLabelText("Source document status")).toHaveTextContent("Conflict");
  expect(screen.getByRole("alert")).toHaveTextContent(
    "index.html was removed from disk while you were editing.",
  );
  expect(editor.state.doc.toString()).toBe("<h1>Sales</h1><p>draft</p>");
});

test("the tab of a removed draft leaves once the author discards the draft", async () => {
  const { shell, editor } = await opened();
  type(editor, "<p>draft</p>");
  await act(() =>
    shell.run(shell.server.send({ event: "document.removed", data: { id: index.id } })),
  );
  const alert = await screen.findByRole("alert");
  fireEvent.click(within(alert).getByRole("button", { name: "Discard my edits" }));

  await waitFor(() => expect(screen.queryByRole("tab", { name: "index.html" })).toBeNull());
  expect(screen.getByRole("tab", { name: "view.toml" })).toBeInTheDocument();
});

test("a document without a draft leaves with its file", async () => {
  const { shell } = await opened();
  await act(() =>
    shell.run(shell.server.send({ event: "document.removed", data: { id: index.id } })),
  );
  await waitFor(() => expect(screen.queryByRole("tab", { name: "index.html" })).toBeNull());
});

test("undo takes back the author's edit and keeps another writer's version", async () => {
  const { shell, editor } = await opened();
  type(editor, "<p>mine</p>");
  const agent = "<h1>Sales</h1><p>mine</p><!-- agent -->";
  await savedThenWritten(shell, agent);
  await waitFor(() => expect(editor.state.doc.toString()).toBe(agent));
  expect(screen.getByLabelText("Source document status")).toHaveTextContent("Updated from disk");

  press(editor, "z");
  expect(editor.state.doc.toString()).toBe("<h1>Sales</h1><!-- agent -->");
  press(editor, "y");
  expect(editor.state.doc.toString()).toBe(agent);
});

test.each([
  [
    "on both sides of the author's edit",
    '<h1 class="wide">Sales</h1>\n<p>mine</p>\n<footer>2026</footer>\n',
    '<h1 class="wide">Sales</h1>\n<footer>2026</footer>\n',
  ],
  [
    "over the author's words",
    "<h1>Sales</h1>\n<p>a minor line</p>\n<footer>2025</footer>\n",
    "<h1>Sales</h1>\na minor line<footer>2025</footer>\n",
  ],
])("undo keeps what another writer changed %s", async (_, written, undone) => {
  const heading = "<h1>Sales</h1>\n";
  const { shell, editor } = await opened(`${heading}<footer>2025</footer>\n`);
  type(editor, "<p>mine</p>\n", heading.length);
  await savedThenWritten(shell, written);
  await waitFor(() => expect(editor.state.doc.toString()).toBe(written));

  press(editor, "z");
  expect(editor.state.doc.toString()).toBe(undone);
  press(editor, "y");
  expect(editor.state.doc.toString()).toBe(written);
});

test("the save shortcut works outside the editor and leaves marimo's own to marimo", async () => {
  const { shell, editor } = await opened();
  type(editor, "<p>draft</p>");
  const toolbar = screen.getByRole("button", { name: "Preview" });
  // marimo toggles its helper panel with this one.
  expect(fireEvent.keyDown(toolbar, { key: "S", ctrlKey: true, shiftKey: true })).toBe(true);
  // The shell takes the key from the browser, which would save the page.
  expect(fireEvent.keyDown(toolbar, { key: "s", ctrlKey: true })).toBe(false);
  const request = await act(() =>
    shell.run(shell.server.answer({ kind: "accept", body: index }, "document.write")),
  );
  expect(request).toMatchObject({ payload: { content: "<h1>Sales</h1><p>draft</p>" } });
});

test("marimo's run shortcut leaves the document alone", async () => {
  const { editor } = await opened();
  fireEvent.keyDown(editor.contentDOM, { key: "Enter", code: "Enter", ctrlKey: true });
  expect(editor.state.doc.toString()).toBe("<h1>Sales</h1>");
});

test("a diagnostic's place opens in a file the editor has not loaded", async () => {
  const styles = document({ id: "report/main.css", path: "main.css", language: "css" });
  const shell = await mount({ views: [report], documents: [styles, index], builds: [build()] });
  mounted = shell;
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { view: "report", url: "http://127.0.0.1:9/_studio/open#key=k" } },
      "view.launch",
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "Code", pressed: false }));
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { ...styles, content: "h1 { color: teal; }" } },
      "document.read",
    ),
  );
  await screen.findByLabelText("main.css source");

  // The failed build names index.html at line 2, column 1.
  fireEvent.click(screen.getAllByRole("button", { name: "Open index.html:2:1 in Code" })[0]);
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { ...index, content: "<main>\n<h1>Sales</h1>\n</main>" } },
      "document.read",
    ),
  );

  const editor = EditorView.findFromDOM(await screen.findByLabelText("index.html source"))!;
  await waitFor(() => expect(editor.state.selection.main.head).toBe("<main>\n".length));
});

test("a diagnostic's place opens on a removed draft's tab and keeps its undo history", async () => {
  const shell = await mount({ views: [report], documents: [manifest, index], builds: [build()] });
  mounted = shell;
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { view: "report", url: "http://127.0.0.1:9/_studio/open#key=k" } },
      "view.launch",
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "Code", pressed: false }));
  fireEvent.click(await screen.findByRole("tab", { name: "index.html" }));
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { ...index, content: "<main>\n<h1>Sales</h1>\n</main>" } },
      "document.read",
    ),
  );
  const editor = EditorView.findFromDOM(await screen.findByLabelText("index.html source"))!;
  type(editor, "<p>draft</p>");
  await act(() =>
    shell.run(shell.server.send({ event: "document.removed", data: { id: index.id } })),
  );
  const tab = await screen.findByRole("tab", { name: "index.html" });
  await waitFor(() => expect(tab).toHaveAccessibleDescription(/^Removed from disk/));

  // The failed build names index.html at line 2, column 1.
  fireEvent.click(screen.getAllByRole("button", { name: "Open index.html:2:1 in Code" })[0]);

  await waitFor(() => expect(editor.state.selection.main.head).toBe("<main>\n".length));
  expect(tab).toHaveAttribute("aria-selected", "true");
  fireEvent.keyDown(editor.contentDOM, { key: "z", code: "KeyZ", ctrlKey: true });
  expect(editor.state.doc.toString()).toBe("<main>\n<h1>Sales</h1>\n</main>");
});
