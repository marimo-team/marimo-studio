# Studio shell

The Studio shell is the author's workspace on the Studio origin: a view menu,
the Code editor, Preview frames of the selected view, and, when Studio
started marimo, marimo's editor in the Notebook pane. It is a React 19
application in `packages/studio`, with state in
[`@effect/atom-react`](https://github.com/Effect-TS/effect) atoms over the
workspace API. It reads and writes only through `/api` on the Studio origin.
Each view's pages run on an origin of the view's own and never share state
with the shell.

## Modules

| Module             | Owns                                                                                                                                    |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------- |
| `src/main.tsx`     | The composition root: `Workspace.layer` over `Session.layer` on `api/` beside the document, rendered into `#marimo-studio-root`         |
| `src/Workspace.ts` | Follows `/api/events` and sends commands with `Idempotency-Key` and `If-Match`. A `412` is a stale record                               |
| `src/State.ts`     | A pure reducer from the workspace stream to the records the shell shows                                                                 |
| `src/Shell.ts`     | Atoms: workspace state, the chosen view in the `view` query parameter, the layout, open documents, preview frames, and commands         |
| `src/Document.ts`  | Edits one source document and saves it with its revision as the precondition                                                            |
| `src/Preview.ts`   | Preview frames. Each load starts with `view.launch`, the new frame loads behind the old one, and a newer launch supersedes an older one |
| `src/Layout.ts`    | Notebook, Code, and Preview as a tree of panes, stored in `localStorage` under `marimo-studio:layout`                                   |
| `src/ui/`          | React components. `SourceEditor.tsx` (CodeMirror) and its language packs load on demand                                                 |

`apps/browser/src/studio.ts` calls `startStudio` with the brand marks, and the
Studio origin serves the result at `/`. Atoms that own resources set their
idle time explicitly. The shell keeps a document alive while it has unsaved
edits, an outstanding write, or a conflict. Other documents expire five
minutes after their last pane closes. Preview
frames and the Sources poll stop when their panes close. While the Sources
sheet is open, the shell refreshes the inventory every four seconds and
when the tab becomes visible. It skips ticks during a read or while the tab
is hidden.

## Lifecycle

`open` prints a Studio link whose launch key the `/open` page redeems for a
cookie on the Studio origin. The shell then follows the workspace stream.
The shell shows the view in `?view=`, else the view it holds open, `opened`
in `Shell.ts`. That is the default view when the workspace stream first lists
a view, and the default view again once another writer removes it. The
step that applies each change of the records keeps it, so
`marimo-studio view default` moves nobody who is already looking at a
view. Selecting a view launches it: `view.launch`
returns a link with a fresh key
on the view's origin, and the preview frame opens it. The shell document's
`frame-src` admits `http://127.0.0.1:*` and `http://localhost:*`, since a view created after the
shell loaded gets a new port and a loaded document's policy stays fixed. A
link in a frame to another view's page goes to that view's origin, whose
page tells the shell which view it shows.

### Live editing

Code saves a draft 350 ms after the last edit. If a previous write is still
running, the next save waits for its response and any time left on that
delay. Each save names its base revision in `If-Match`. If a response gets
lost, a read that matches the attempted write confirms the new base and
preserves anything typed since.

A concurrent change answers `412` with the current document for comparison.
**Overwrite** applies to the displayed revision. If another edit arrives
first, Studio keeps the draft and shows the new comparison.

Code keeps showing the document it opened until the author picks another
tab. `Shell.tab(view)` holds that document's path from the step that first
lists one. A document with unsaved edits, a write in flight, or a conflict keeps
its tab when another writer removes or renames its file. `Shell.held` keeps
the last record of each such document, the tab reads **Removed from disk**,
and the draft stays until the author discards it. A version from disk
replaces the text of a document without unsaved edits by changing only the
range that differs, outside the editor's undo history. Undo then takes back
the author's own edits and keeps the other writer's.

Preview loads a new publication behind the visible frame. A newer revision
cancels the pending launch or frame. Returning to the visible revision
keeps that page running. At [`DOMContentLoaded`](https://developer.mozilla.org/en-US/docs/Web/API/Document/DOMContentLoaded_event),
the page announces its view and the revision served in its HTML. The shell
checks the sending frame, origin, view and revision before switching.
Notebook results can continue arriving after the switch.

The page on screen posts its diagnostics after `FRAME_SHOWN`. `PreviewPane`
keeps those of the shown frame in `Shell.page(view)` and lists them below the
page, except those with scope `runtime`, which the page's own notice shows
inside the frame. The toolbar's view status repeats the notice's text and
counts the listed ones. Choosing a diagnostic's
location sets `Shell.reveal(view)`, and the Source pane moves its editor's
cursor there once the document's editor mounts.

Launch attempts share a 15-second deadline. The new page has another 15
seconds to announce itself. If either deadline expires, the shell keeps
the previous preview visible and offers a retry. See the
[live editing model](../testing.md#live-editing) for the orderings the
tests explore.

A build whose diagnostics include `view-project-missing` shows its view as
**Removed from disk** in place of a failed build. The shell reads only a
failed connection as **Studio could not reach its server**. Any other answer
it cannot read names its HTTP status.

## The dock in marimo's editor

`src/Dock.ts` is the dock that marimo's editor page loads when Studio runs
inside marimo's server, built as `dock.js` by `apps/browser/src/dock.ts`. It
exchanges the page's dock key for where Studio stands, resolves the shell's
link against the exchange's URL, which keeps a link on the editor's origin
below any prefix, and shows a rail in
a shadow root on the page's right edge. Its panel frames the shell's launch
link, and one rule in marimo's document, `PANEL_RULE`, narrows marimo's page
beside the rail or panel. marimo positions its editor and floating controls
relative to the document body, so the rule gives that body a right margin.

The rail is 36 pixels wide and holds the **Studio** button at its top. It shows
**Studio starting…** while the dock waits for the next long poll and
**Studio unavailable** if startup fails. Opening the panel then shows the
server's explanation. Closing the panel keeps a loaded shell mounted.
The initial width is 40% of the window, clamped to 360–520 pixels, and the
panel always leaves marimo's page 640 pixels. In a window narrower than 1000
pixels, which cannot hold both, the open panel covers marimo's page instead,
which keeps its width under it, and **Close Studio** returns to the page.
`localStorage` keeps the panel's width and open state under
`marimo-studio:dock`.

`src/Commands.ts` declares each command's label and optional shortcut.
The dock and shell each bind the actions they own. `Ctrl+;` switches focus
between the notebook and Studio. `Ctrl+Shift+;` toggles the panel and leaves
focus in the notebook when both fit. On Windows, use `Ctrl+'` to toggle the
panel because marimo uses `Ctrl+Shift+;` to unfold cells. The bindings use the
physical positions of the keys on a US keyboard. Preview pages handle their
own keys. **Open Studio in new tab** links to the shell with the current
view in `?view=`.

`src/DockMessages.ts` defines the exchange between the dock and the shell.
The shell sends `SHELL_READY`. The dock answers with `THEME` and sends it
again when marimo's color scheme changes. The shell then takes over **Close
Studio**, which sends `CLOSE` to the dock. Each document remembers its own
focus target. The dock sends `FOCUS_STUDIO` to restore focus in the shell,
and the shell sends `FOCUS_EDITOR` to return to the notebook. The dock
checks the sending frame and origin before acting on a request. When the
shell's document unloads it sends `SHELL_LEAVING`. The dock supplies its own
close button until the shell loads, and again when the frame shows another
document, such as a browser's network error page. After a
Preview frame posts `CONTROLS_SENT`, the shell offers **Reload editor**,
which sends `RELOAD_EDITOR`, and the dock reloads marimo's editor page.

When neither a view nor a Notebook pane is available, `Studio` explains
what a view is and offers **Add view** in the panel. When a pane is
available, **Add view** sits in the toolbar. Both open the shell's
**New view** dialog.

## Layout

The workspace record's `editor` and the shown view decide which surfaces the
shell can show. `Layout.available` returns Code and Preview while a view is
shown, plus Notebook when `editor` is a link. Every layout operation takes
that set, and `Layout.tree` drops the panes of other surfaces, so a layout
saved with the Notebook opens without it in a workspace whose `editor` is
null, and a notebook without views shows the Notebook alone. `Layout.restore`
opens Preview beside Notebook when the editor is available and beside Code
otherwise. `Layout.toggle` adds or hides a pane and restores the custom
arrangement when the visible panes match it.
The browser remembers the divider positions of each split,
the custom arrangement, and the pane selected in narrow windows. The narrow
selection can be any available pane and leaves the desktop layout intact.

`Studio` renders one `Panes` for a notebook with views and without, and
`Panes` mounts one pane per available surface and hides a pane the layout
leaves out. Neither the Notebook frame nor a preview frame reloads when the
layout changes, and the Notebook frame stays in the document when the first
view appears or the last one goes. The Notebook frame opens `editor` at the
loopback name the shell was reached at, since `localhost` and `127.0.0.1` are
two sites and a browser withholds marimo's session cookie from a frame of the
other one. marimo trades the link's `access_token` for that cookie with a
redirect. The shell document's `frame-src` admits marimo's origin like a
view's.

## Tests

| Invariant                                                                              | Test                                      |
| -------------------------------------------------------------------------------------- | ----------------------------------------- |
| The workspace layer meets the stream contract                                          | `packages/studio/tests/Workspace.test.ts` |
| Reducer, layout, preview transitions                                                   | `packages/studio/tests/`                  |
| A layout shows only the surfaces its workspace can show, now and when reopened         | `packages/studio/tests/Layout.test.ts`    |
| The Notebook frame stays in the document across layouts and the first and last view    | `packages/studio/tests/Studio.test.tsx`   |
| Views, Code saves, conflicts, failed builds, view creation, layouts, reload on publish | `apps/e2e/tests/shell.spec.ts`            |
