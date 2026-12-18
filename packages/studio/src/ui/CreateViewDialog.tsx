import type { FormEvent } from "react";

import { XIcon } from "lucide-react";
import { useEffect, useRef } from "react";

import type { Starter } from "../State.ts";
import type { Notice } from "./Notice.tsx";
import type { ViewDraftModel } from "./useViewDraft.ts";

import { NoticeActions } from "./Notice.tsx";
import { StarterDetails } from "./StarterDetails.tsx";
import { StarterList } from "./StarterList.tsx";
import { isViewName, VIEW_NAME_MAX_BYTES, VIEW_NAME_PATTERN } from "./useViewDraft.ts";
import { ViewSettings } from "./ViewSettings.tsx";

const MESSAGE_ROLES = {
  error: "alert",
  warning: "status",
} as const;

/** Where the starter catalog is: loading, listed, or failed with `message`. */
export type CatalogState =
  | { readonly phase: "loading" }
  | { readonly phase: "ready" }
  | { readonly phase: "error"; readonly message: string };

const CatalogNotice = ({
  catalog,
  empty,
  onRetry,
}: {
  catalog: CatalogState;
  empty: boolean;
  onRetry: () => void;
}) => {
  if (catalog.phase === "error") {
    return (
      <div className="studio-starter-catalog-error" role="alert">
        <span>{catalog.message}</span>
        <button type="button" className="studio-control" onClick={onRetry}>
          Retry view choices
        </button>
      </div>
    );
  }
  if (empty && catalog.phase === "ready") {
    return <p className="studio-form-hint">No view choices are available.</p>;
  }
  if (empty) {
    return (
      <p className="studio-form-hint" role="status" aria-live="polite">
        Loading view choices…
      </p>
    );
  }
  return null;
};

export interface CreateViewDialogProps {
  open: boolean;
  busy: boolean;
  draft: ViewDraftModel;
  /** The notebook has no view yet, so the new view becomes its default. */
  firstView: boolean;
  starters: ReadonlyArray<Starter>;
  catalog: CatalogState;
  viewRoot: string;
  previewUrl: (starter: Starter) => string | null;
  message?: Notice | undefined;
  submitLabel: string;
  onCancel: () => void;
  onRetryCatalog: () => void;
  onSubmit: (event: FormEvent) => void;
}

export const CreateViewDialog = ({
  open,
  busy,
  draft,
  firstView,
  starters,
  catalog,
  viewRoot,
  previewUrl,
  message,
  submitLabel,
  onCancel,
  onRetryCatalog,
  onSubmit,
}: CreateViewDialogProps) => {
  const dialog = useRef<HTMLDialogElement>(null);
  const nameInput = useRef<HTMLInputElement>(null);
  const pressedBackdrop = useRef(false);
  const selected = draft.selected;
  const folder = `${viewRoot || "views"}/${isViewName(draft.value.name) ? draft.value.name : "…"}/`;

  useEffect(() => {
    const element = dialog.current;
    if (!element) {
      return;
    }
    if (open && !element.open) {
      element.showModal();
      nameInput.current?.focus();
      nameInput.current?.select();
    } else if (!open && element.open) {
      element.close();
    }
  }, [open]);

  // Keep the selected starter in view: the preselected one sorts anywhere in
  // the catalog, which can arrive after the dialog opens.
  const selectedId = selected?.id;
  useEffect(() => {
    if (!open || !selectedId) {
      return;
    }
    const frame = globalThis.requestAnimationFrame(() =>
      dialog.current
        ?.querySelector(".studio-starter-option[data-selected]")
        ?.scrollIntoView({ block: "nearest" }),
    );
    return () => globalThis.cancelAnimationFrame(frame);
  }, [open, selectedId]);

  return (
    <dialog
      ref={dialog}
      className="studio-create-view-dialog"
      aria-labelledby="studio-create-view-title"
      aria-describedby="studio-create-view-description"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) {
          onCancel();
        }
      }}
      onClose={(event) => {
        // The browser can close a modal dialog without a cancelable event, such
        // as on a repeated Escape. Keep a pending creation visible, and treat
        // any other native close as a cancel so the owner's state follows.
        if (!open) {
          return;
        }
        if (busy) {
          event.currentTarget.showModal();
        } else {
          onCancel();
        }
      }}
      onPointerDown={(event) => {
        pressedBackdrop.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        const fromBackdrop = pressedBackdrop.current && event.target === event.currentTarget;
        pressedBackdrop.current = false;
        if (fromBackdrop && !busy) {
          onCancel();
        }
      }}
    >
      {open ? (
        <form className="studio-create-view-form" aria-busy={busy} onSubmit={onSubmit}>
          <header className="studio-create-view-header">
            <h2 id="studio-create-view-title">New view</h2>
            <p id="studio-create-view-description">
              Pick a starter. Studio copies its files into the view folder and builds the first
              preview.
            </p>
            <button
              type="button"
              className="studio-control studio-icon-button studio-dialog-close"
              aria-label="Close"
              disabled={busy}
              onClick={onCancel}
            >
              <XIcon className="studio-control-icon" aria-hidden="true" />
            </button>
          </header>
          <div className="studio-create-view-body">
            <StarterList
              starters={starters}
              selected={draft.value.starter}
              previewUrl={previewUrl}
              notice={
                <CatalogNotice
                  catalog={catalog}
                  empty={starters.length === 0}
                  onRetry={onRetryCatalog}
                />
              }
              onSelect={(starter) => draft.update({ starter })}
            />
            <div className="studio-starter-pane">
              {selected ? (
                <div className="studio-starter-pane-content">
                  <StarterDetails
                    starter={selected}
                    previewUrl={previewUrl(selected)}
                    folder={folder}
                  />
                  <ViewSettings
                    draft={draft}
                    starter={selected}
                    firstView={firstView}
                    busy={busy}
                  />
                </div>
              ) : null}
            </div>
          </div>
          <footer className="studio-create-view-footer">
            <div className="studio-view-name">
              <label htmlFor="studio-view-name">Name</label>
              <span className="studio-view-name-field">
                <span aria-hidden="true">{viewRoot ? `${viewRoot}/` : null}</span>
                <input
                  ref={nameInput}
                  id="studio-view-name"
                  name="name"
                  type="text"
                  autoComplete="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  aria-describedby="studio-view-name-hint"
                  pattern={VIEW_NAME_PATTERN}
                  placeholder="executive-report"
                  maxLength={VIEW_NAME_MAX_BYTES}
                  required
                  disabled={busy}
                  value={draft.value.name}
                  onChange={(event) => draft.update({ name: event.target.value })}
                />
              </span>
            </div>
            {message ? (
              <p
                key="message"
                id="studio-view-name-hint"
                className="studio-form-message"
                data-state={message.state}
                role={MESSAGE_ROLES[message.state]}
              >
                {message.text}
                <NoticeActions notice={message} />
              </p>
            ) : (
              <p key="hint" id="studio-view-name-hint" className="studio-form-hint">
                Lowercase letters, digits, and hyphens
              </p>
            )}
            <div className="studio-form-actions">
              <button type="button" className="studio-control" disabled={busy} onClick={onCancel}>
                Cancel
              </button>
              <button
                type="submit"
                className="studio-control studio-primary-action"
                disabled={busy || selected?.availability.available !== true}
              >
                {submitLabel}
              </button>
            </div>
          </footer>
        </form>
      ) : null}
    </dialog>
  );
};
