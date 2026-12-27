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
 * marimo's editor for the notebook at `editor`, in the session the views
 * read, so an edit there reaches the Preview.
 */
export const NotebookPane = ({ editor }: { editor: string }) => (
  <div className="studio-pane-content">
    <iframe
      src={editorAt(editor, globalThis.location.hostname)}
      title="Notebook"
      allow="clipboard-read; clipboard-write"
    />
  </div>
);
