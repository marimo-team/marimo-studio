import { XIcon } from "lucide-react";
import { useState } from "react";

const LOOPBACK_NAMES: ReadonlySet<string> = new Set(["localhost", "127.0.0.1"]);

/**
 * `editor` at `shell`, the loopback name the shell was reached at, when both
 * name loopback. `localhost` and `127.0.0.1` are two sites, and a browser
 * withholds marimo's `SameSite` session cookie from a frame of the other
 * site. Any other link stays as it is.
 */
export const editorAt = (editor: string, shell: string): string => {
  const link = new URL(editor);
  if (link.hostname === shell || !LOOPBACK_NAMES.has(link.hostname) || !LOOPBACK_NAMES.has(shell)) {
    return editor;
  }
  link.hostname = shell;
  return link.href;
};

/**
 * Says that marimo's editor shows a control at a value from before a change
 * in Preview, and offers `reload` under `label`. marimo sends a control's new
 * value to no other client, and an editor reads every value when it loads. The
 * author can keep the editor as it is, and the line stays away until it loads
 * again.
 */
export const EditorBehind = ({ label, reload }: { label: string; reload: () => void }) => {
  const [dismissed, setDismissed] = useState(false);
  return dismissed ? null : (
    <div className="studio-editor-behind">
      <p role="status">{"marimo's editor shows this control's earlier value."}</p>
      <button type="button" className="studio-notice-action" onClick={reload}>
        {label}
      </button>
      <button
        type="button"
        className="studio-control studio-icon-button"
        aria-label="Dismiss"
        title="Dismiss"
        onClick={() => setDismissed(true)}
      >
        <XIcon className="studio-control-icon" aria-hidden />
      </button>
    </div>
  );
};

/**
 * marimo's editor for the notebook at `editor`, in the session the views
 * read, so an edit there reaches the Preview. `onReload` loads the editor
 * again while `behind`.
 */
export const NotebookPane = ({
  editor,
  behind,
  onReload,
}: {
  editor: string;
  behind: boolean;
  onReload: () => void;
}) => (
  <div className="studio-pane-content studio-notebook-content">
    {behind ? <EditorBehind label="Reload notebook" reload={onReload} /> : null}
    <iframe
      src={editorAt(editor, globalThis.location.hostname)}
      title="Notebook"
      allow="clipboard-read; clipboard-write"
    />
  </div>
);
