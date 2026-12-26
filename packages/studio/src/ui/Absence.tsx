/** What the shell says of a notebook without live results, and the way to marimo, which runs it. @module */
import type * as Api from "@marimo-studio/protocol/Workspace";

import { useAtomSet, useAtomValue } from "@effect/atom-react";
import { Exit } from "effect";
import { AsyncResult } from "effect/reactivity";
import { ExternalLinkIcon } from "lucide-react";
import { useState } from "react";

import type * as State from "../State.ts";

import { describeCause } from "../errors.ts";
import { useShell } from "./context.ts";

type Source = typeof Api.NotebookSource.Type;

/** The file name at the end of `path`. */
export const filename = (path: string) => path.split(/[\\/]/).at(-1) ?? path;

/** What the shell calls `source`: its name, or the default notebook's file. */
export const label = (source: Source) =>
  source.name ?? filename(source.path ?? source.running?.path ?? "Notebook");

/** Whether the author has to run `source` in marimo before pages show live results. */
const waits = (source: Source) =>
  source.status === "connected" && (source.results === "none" || source.results === "saved");

/** Why `source` shows no live results, or null when it does. */
export const absence = (source: Source, subject = "This notebook"): string | null => {
  if (source.results === "running") {
    return "Running…";
  }
  switch (source.status) {
    case "offline":
      return source.reason ?? `${subject} is not open in marimo.`;
    case "unavailable":
      return source.reason ?? "marimo did not answer.";
    case "ambiguous":
      return "Several hosts serve this file. Reopen with --attach to choose one.";
    case "connected":
      if (!waits(source)) {
        return null;
      }
  }
  const state = source.results === "none" ? `${subject} has not run.` : `${subject} has stopped.`;
  switch (source.editor) {
    case "here":
      return state;
    case "open":
      return `${state} Run it in the marimo tab you have open.`;
    case "closed":
      return state;
    case "unavailable":
      return `${state} Run it in marimo.`;
  }
};

/** Ask the notebook's host to show `source` in marimo's editor, and say why it refused. */
const useOpen = (workspace: State.Workspace, source: Source) => {
  const send = useAtomSet(useShell().openSource, { mode: "promiseExit" });
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState<string>();
  const open = async () => {
    setBusy(true);
    setRefusal(undefined);
    const result = await send({ etag: workspace.etag, name: source.name });
    setBusy(false);
    if (Exit.isFailure(result)) {
      setRefusal(describeCause(result.cause));
    } else if (result.value.url !== null) {
      window.open(result.value.url, "_blank", "noopener");
    }
  };
  return { busy, refusal, open };
};

/** The icon that opens `source` in marimo, where its host can and no tab has it open. */
export const OpenIcon = ({ workspace, source }: { workspace: State.Workspace; source: Source }) => {
  const { busy, refusal, open } = useOpen(workspace, source);
  return source.editor !== "closed" || absence(source) !== null ? null : (
    <button
      type="button"
      className="studio-control studio-icon-button"
      aria-label={`Open ${label(source)} in marimo`}
      title={refusal ?? "Open in marimo"}
      disabled={busy}
      onClick={() => void open()}
    >
      <ExternalLinkIcon aria-hidden />
    </button>
  );
};

/** `text` about `source`, with the button that opens it in marimo. */
export const Absence = ({
  workspace,
  source,
  text,
}: {
  workspace: State.Workspace;
  source: Source;
  text: string;
}) => {
  const { busy, refusal, open } = useOpen(workspace, source);
  return (
    <div className="studio-source-absence">
      <p role={refusal === undefined ? "status" : "alert"}>{refusal ?? text}</p>
      {waits(source) && source.editor === "closed" ? (
        <button
          type="button"
          className="studio-control"
          disabled={busy}
          onClick={() => void open()}
        >
          <ExternalLinkIcon aria-hidden />
          Open in marimo
        </button>
      ) : null}
    </div>
  );
};

/** A line over the preview of `view` for each notebook it reads that has no live results. */
export const PreviewAbsence = ({
  workspace,
  view,
}: {
  workspace: State.Workspace;
  view: string;
}) => {
  const list = AsyncResult.getOrElse(useAtomValue(useShell().waiting), () => null);
  const read = (list?.sources ?? []).filter((source) => source.views.includes(view));
  const lines = read.flatMap((source) => {
    const text = absence(source, read.length === 1 ? undefined : label(source));
    // A page follows a run by itself.
    return text === null || source.results === "running" ? [] : [{ source, text }];
  });
  return lines.length === 0 ? null : (
    <div className="studio-preview-status-panel studio-preview-absence" data-rendered="true">
      {lines.map(({ source, text }) => (
        <Absence key={source.name ?? ""} workspace={workspace} source={source} text={text} />
      ))}
    </div>
  );
};
