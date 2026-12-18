/**
 * The Code pane keeps what the author typed when another writer changes the
 * document's file: removes it, renames it, or writes it.
 *
 * @module
 */
import { EditorView } from "@uiw/react-codemirror";
import { act, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test } from "vite-plus/test";

import type { Mounted } from "./shell.tsx";

import { document, view } from "./fixtures.ts";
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

/** The shell on `report` with its source open in the Code pane. */
async function opened(): Promise<{ shell: Mounted; editor: EditorView }> {
  const shell = await mount({ views: [report], documents: [manifest, index] });
  mounted = shell;
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { view: "report", url: "http://127.0.0.1:9/_studio/open#key=k" } },
      "view.launch",
    ),
  );
  await shell.run(
    shell.server.answer(
      { kind: "accept", body: { ...index, content: "<h1>Sales</h1>" } },
      "document.read",
    ),
  );
  const code = screen.getByRole("button", { name: "Code", pressed: false });
  await act(() => code.click());
  const content = await screen.findByLabelText("index.html source");
  const editor = EditorView.findFromDOM(content);
  expect(editor).not.toBeNull();
  return { shell, editor: editor! };
}

/** The author types `text` at the end of the document. */
const type = (editor: EditorView, text: string) =>
  act(() => {
    editor.dispatch({
      changes: { from: editor.state.doc.length, insert: text },
      userEvent: "input.type",
    });
  });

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
  await type(editor, "<p>draft</p>");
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
  await type(editor, "<p>draft</p>");
  await act(() =>
    shell.run(shell.server.send({ event: "document.removed", data: { id: index.id } })),
  );
  const alert = await screen.findByRole("alert");
  await act(() => within(alert).getByRole("button", { name: "Discard my edits" }).click());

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
