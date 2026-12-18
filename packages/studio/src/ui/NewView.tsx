import type { FormEvent } from "react";

import { useAtomRefresh, useAtomSet, useAtomValue } from "@effect/atom-react";
import { Exit } from "effect";
import { AsyncResult } from "effect/reactivity";
import { useState } from "react";

import type * as State from "../State.ts";
import type { CatalogState } from "./CreateViewDialog.tsx";
import type { Notice } from "./Notice.tsx";

import { describeCause } from "../errors.ts";
import { starterPreviewPath } from "../Workspace.ts";
import { useShell } from "./context.ts";
import { CreateViewDialog } from "./CreateViewDialog.tsx";
import { workspaceFailure } from "./notices.ts";
import { useViewDraft } from "./useViewDraft.ts";

/**
 * The New view dialog over the starter catalog. It creates the view against
 * the workspace etag the author saw, and reports the new view to `onCreated`.
 */
export const NewView = (props: Props) => (props.open ? <Dialog {...props} /> : null);

interface Props {
  readonly open: boolean;
  readonly firstView: boolean;
  readonly workspace: State.Workspace;
  readonly onCancel: () => void;
  readonly onCreated: (view: State.View) => void;
}

// The catalog loads when the dialog opens.
const Dialog = ({ firstView, workspace, onCancel, onCreated }: Props) => {
  const shell = useShell();
  const starters = useAtomValue(shell.starters);
  const retryCatalog = useAtomRefresh(shell.starters);
  const create = useAtomSet(shell.createView, { mode: "promiseExit" });
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>();
  const list = AsyncResult.getOrElse(starters, () => null);
  const draft = useViewDraft({
    starters: list?.starters ?? [],
    defaultStarter: list?.default_starter ?? "",
    initialName: firstView ? "dashboard" : "",
  });
  let catalog: CatalogState = { phase: "loading" };
  if (AsyncResult.isSuccess(starters)) {
    catalog = { phase: "ready" };
  } else if (AsyncResult.isFailure(starters) && !starters.waiting) {
    catalog = { phase: "error", message: describeCause(starters.cause) };
  }

  const submit = async (etag: State.Workspace["etag"]) => {
    const request = draft.request(firstView);
    if (request === null || busy) {
      return;
    }
    if (draft.selected?.availability.available !== true) {
      setNotice({
        state: "error",
        text: draft.selected?.availability.action ?? "Choose an available starter.",
      });
      return;
    }
    setBusy(true);
    setNotice(undefined);
    const exit = await create({ etag, request });
    setBusy(false);
    if (Exit.isSuccess(exit)) {
      draft.reset();
      onCreated(exit.value);
      return;
    }
    setNotice(workspaceFailure(exit.cause, (current) => void submit(current.etag)));
  };

  return (
    <CreateViewDialog
      open
      busy={busy}
      draft={draft}
      firstView={firstView}
      starters={list?.starters ?? []}
      catalog={catalog}
      viewRoot={workspace.view_root}
      previewUrl={starterPreviewPath}
      message={notice}
      submitLabel={busy ? "Creating…" : "Create view"}
      onCancel={() => {
        if (busy) {
          return;
        }
        setNotice(undefined);
        onCancel();
      }}
      onRetryCatalog={retryCatalog}
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        void submit(workspace.etag);
      }}
    />
  );
};
