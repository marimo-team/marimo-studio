/** A message the shell shows about a request, with the action that resolves it. @module */

export interface Notice {
  readonly state: "error" | "warning";
  readonly text: string;
  /** What the author can do about it, such as continuing from the current state. */
  readonly action?: { readonly label: string; readonly run: () => void } | undefined;
}

export const NoticeActions = ({ notice }: { notice: Notice }) =>
  notice.action === undefined ? null : (
    <button type="button" className="studio-notice-action" onClick={notice.action.run}>
      {notice.action.label}
    </button>
  );
