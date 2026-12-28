import type { ReactNode } from "react";

import { Component } from "react";

interface Props {
  readonly children: ReactNode;
  /** Drop what the page sent, before Preview shows again. */
  readonly onRetry: () => void;
}

/**
 * Keep a failure to show Preview inside its pane. A page in Preview sends
 * the shell messages, and an error they cause must not unmount Code, which
 * holds the author's drafts.
 */
export class PreviewBoundary extends Component<Props, { failed: boolean }> {
  override state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  override render() {
    return this.state.failed ? (
      <div className="studio-preview-status-panel" data-rendered="false">
        <div role="alert">
          <strong>Preview stopped working</strong>
          <button
            type="button"
            className="studio-control"
            onClick={() => {
              this.props.onRetry();
              this.setState({ failed: false });
            }}
          >
            Retry preview
          </button>
        </div>
      </div>
    ) : (
      this.props.children
    );
  }
}
