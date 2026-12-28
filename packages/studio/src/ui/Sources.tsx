import type * as Api from "@marimo-studio/protocol/Workspace";

import { useAtomRefresh, useAtomSet, useAtomValue } from "@effect/atom-react";
import * as Reference from "@marimo-studio/protocol/Reference";
import { Exit } from "effect";
import { AsyncResult } from "effect/reactivity";
import {
  ArrowLeftIcon,
  CheckIcon,
  ChevronRightIcon,
  CopyIcon,
  NotebookIcon,
  PlusIcon,
  SearchIcon,
  XIcon,
} from "lucide-react";
import { useEffect, useState } from "react";

import type * as State from "../State.ts";

import { describeCause } from "../errors.ts";
import { Absence, absence, filename, label, OpenIcon } from "./Absence.tsx";
import { useShell } from "./context.ts";

type Source = typeof Api.NotebookSource.Type;
type Item = typeof Api.SourceItem.Type;
type Running = typeof Api.RunningNotebook.Type;
type Snippets = typeof Api.Snippets.Type;

const targetName = (target: Running) => filename(target.path ?? target.name);

const targetDetail = (target: Running, targets: ReadonlyArray<Running>) => {
  const peers = targets.filter(
    (other) => other !== target && targetName(other) === targetName(target),
  );
  if (!peers.length) {
    return null;
  }
  const folders = (path: string | null) => path?.split(/[\\/]/).slice(0, -1) ?? [];
  const parents = folders(target.path);
  const others = peers.map((peer) => folders(peer.path));
  for (let depth = 1; depth <= parents.length; depth++) {
    const suffix = parents.slice(-depth).join("/");
    if (suffix && others.every((parts) => parts.slice(-depth).join("/") !== suffix)) {
      return suffix;
    }
  }
  return target.attach;
};

const status = {
  ready: "Ready",
  stale: "Stale",
  running: "Running",
  unrun: "Not run",
  error: "Error",
  unknown: "Status unknown",
};

/**
 * The text that names `item` on a page of `view`. A result of the notebook a
 * plain name already means there, the default one or the only one the view
 * reads, has no prefix.
 */
const reference = (
  source: Source,
  item: Item,
  sources: ReadonlyArray<Source>,
  view: string | undefined,
) => {
  const alone = sources.every(
    (other) => other === source || (view !== undefined && !other.views.includes(view)),
  );
  return Reference.format({ source: alone ? null : source.name, target: item.name });
};

const AddNotebook = ({
  targets,
  unanswered,
  workspace,
  onDone,
}: {
  targets: ReadonlyArray<Running>;
  unanswered: (typeof Api.SourceList.Type)["unanswered"];
  workspace: State.Workspace;
  onDone: () => void;
}) => {
  const shell = useShell();
  const add = useAtomSet(shell.addSource, { mode: "promiseExit" });
  const busy = useAtomValue(shell.addSource).waiting;
  const [choice, select] = useState<string>();
  const selected = targets.find((target) => target.attach === choice);
  const [name, rename] = useState("");
  const [error, announce] = useState("");
  if (!selected) {
    return (
      <div className="studio-targets">
        <strong>Running notebooks</strong>
        {targets.length === 0 && unanswered.length === 0 ? (
          <p>Open another notebook in marimo to see it here.</p>
        ) : null}
        {targets.map((target) => (
          <button
            type="button"
            key={target.attach}
            onClick={() => {
              announce("");
              select(target.attach);
              rename(
                targetName(target)
                  .toLowerCase()
                  .replace(/\.py$/, "")
                  .replaceAll(/[^a-z0-9-]+/g, "-")
                  .replace(/^[^a-z]+/, ""),
              );
            }}
          >
            <NotebookIcon aria-hidden />
            <span>
              <strong>{targetName(target)}</strong> <small>{targetDetail(target, targets)}</small>
            </span>
            <ChevronRightIcon aria-hidden />
          </button>
        ))}
        {unanswered.map(({ name: host, reason }) => (
          <p key={host} role="alert">
            {reason}
          </p>
        ))}
      </div>
    );
  }
  const submit = async () => {
    if (busy) {
      return;
    }
    announce("");
    const result = await add({
      etag: workspace.etag,
      request: { name, attach: selected.attach },
    });
    if (Exit.isSuccess(result)) {
      onDone();
    } else {
      announce(describeCause(result.cause));
    }
  };
  return (
    <form
      className="studio-targets"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <strong>{targetName(selected)}</strong>
      <label>
        Name
        <input
          value={name}
          disabled={busy}
          required
          pattern="[a-z][a-z0-9\-]*"
          title="Start with a lowercase letter. Use lowercase letters, digits and dashes."
          onChange={(event) => rename(event.currentTarget.value)}
        />
      </label>
      <p>
        Pages write its results as <code>{name || "name"}:result</code>.
      </p>
      {selected.saved ? null : (
        <p>
          This notebook is outside the folder. The next time you open Studio, add{" "}
          <code>
            --attach {name}={selected.attach}
          </code>
          .
        </p>
      )}
      {error ? <p role="alert">{error}</p> : null}
      <button className="studio-control" type="submit" disabled={busy}>
        {busy ? "Adding…" : "Add notebook"}
      </button>
    </form>
  );
};

const keyOf = (source: Source, item: Item) => JSON.stringify([source.name, item.kind, item.name]);

const Browse = ({
  workspace,
  sources,
  view,
  snippets,
}: {
  workspace: State.Workspace;
  sources: ReadonlyArray<Source>;
  view: string | undefined;
  /** What a result copies, or undefined for a view whose provider is missing. */
  snippets: Snippets | undefined;
}) => {
  const [filter, setFilter] = useState("");
  const [selection, select] = useState("");
  const [feedback, setFeedback] = useState<{ text: string; copied: boolean }>();
  useEffect(() => {
    if (!feedback?.copied) {
      return;
    }
    const timer = window.setTimeout(() => setFeedback(undefined), 2000);
    return () => window.clearTimeout(timer);
  }, [feedback]);
  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setFeedback({ text, copied: true });
    } catch {
      setFeedback({ text, copied: false });
    }
  };

  // The heading and the prefix appear with a second notebook.
  const alone = sources.length === 1;
  const query = filter.trim().toLowerCase();
  const groups = sources
    .map((source) => {
      const matched = !alone && label(source).toLowerCase().includes(query);
      const items = source.items.filter(
        (item) => matched || item.name.toLowerCase().includes(query),
      );
      return { source, items, matched };
    })
    .filter(({ items, matched }) => matched || items.length > 0 || query === "");
  const active = groups
    .flatMap(({ source, items }) => items.map((item) => ({ source, item })))
    .find(({ source, item }) => keyOf(source, item) === selection);
  const empty = sources.every((source) => source.items.length === 0);
  return (
    <>
      <label className="studio-source-filter" hidden={empty}>
        <SearchIcon aria-hidden />
        <input
          type="search"
          aria-label="Find a variable or cell"
          placeholder="Find a variable or cell"
          value={filter}
          onChange={(event) => {
            setFilter(event.currentTarget.value);
            setFeedback(undefined);
            select("");
          }}
        />
      </label>
      <span role="status" className="studio-visually-hidden">
        {feedback?.copied ? "Copied to clipboard" : ""}
      </span>
      <div className="studio-source-groups">
        {groups.length === 0 ? <p>No matching variables or cells.</p> : null}
        {groups.map(({ source, items }) => {
          const title = label(source);
          const path = source.running?.path ?? source.path;
          const file = source.name !== null && path !== null ? filename(path) : null;
          const grant = `[sources.${source.name}]\ncapabilities = ["values"]`;
          const text = absence(source);
          const hasResults = source.results === "live" || source.results === "saved";
          const grantResult = feedback?.text === grant ? feedback : undefined;
          const results = (
            <>
              {text === null ? null : <Absence workspace={workspace} source={source} text={text} />}
              {source.limits === null ? null : <p>{source.limits}</p>}
              {text === null && items.length === 0 ? <p>No named cells or variables yet.</p> : null}
              {(["variable", "cell"] as const).map((kind) => {
                const entries = items.filter((item) => item.kind === kind);
                return entries.length === 0 ? null : (
                  <section key={kind}>
                    <h3>{kind === "variable" ? "Variables" : "Named cells"}</h3>
                    {entries.map((item) => {
                      const key = keyOf(source, item);
                      const name = reference(source, item, sources, view);
                      const text = snippets?.[item.kind].replaceAll("$name", () => name);
                      const result =
                        text !== undefined && feedback?.text === text ? feedback : undefined;
                      return (
                        <div key={key}>
                          <button
                            type="button"
                            className="studio-source-item"
                            aria-label={`${alone ? "" : `${title} `}${kind} ${item.name}, ${status[item.status]}${text === undefined ? "" : ", Copy"}`}
                            data-selected={key === selection}
                            onMouseEnter={() => select(key)}
                            onFocus={() => select(key)}
                            onClick={() => {
                              select(key);
                              if (text !== undefined) {
                                void copy(text);
                              }
                            }}
                          >
                            <code>{item.name}</code>
                            {item.status === "ready" ||
                            (item.status === "unrun" && !hasResults) ? null : (
                              <small data-status={item.status}>{status[item.status]}</small>
                            )}
                            {result?.copied ? (
                              <span className="studio-source-copied">
                                <CheckIcon aria-hidden /> Copied
                              </span>
                            ) : (
                              <span
                                className="studio-source-copy"
                                hidden={text === undefined}
                                aria-hidden
                              >
                                <CopyIcon /> <span>Copy</span>
                              </span>
                            )}
                          </button>
                          {result && !result.copied ? (
                            <div className="studio-source-manual" role="alert">
                              Clipboard unavailable. Select the text to copy it.
                              <pre>{text}</pre>
                            </div>
                          ) : null}
                        </div>
                      );
                    })}
                  </section>
                );
              })}
            </>
          );
          return alone ? (
            <div key="" className="studio-source-group">
              {results}
            </div>
          ) : (
            <details open key={source.name ?? ""} className="studio-source-group">
              <summary title={path ?? source.running?.name ?? title}>
                <ChevronRightIcon aria-hidden />
                <strong>{title}</strong>
                {file !== null && file.replace(/\.[^.]+$/, "").toLowerCase() !== title ? (
                  <small>{file}</small>
                ) : null}
                <OpenIcon workspace={workspace} source={source} />
              </summary>
              {source.name === null || view === undefined || source.views.includes(view) ? null : (
                <div className="studio-source-grant">
                  Add to <code>{view}/view.toml</code> to use these results.
                  <pre>{grant}</pre>
                  <button type="button" className="studio-control" onClick={() => void copy(grant)}>
                    <CopyIcon aria-hidden />
                    {grantResult?.copied ? "Copied" : "Copy"}
                  </button>
                  {grantResult && !grantResult.copied ? (
                    <p role="alert">Clipboard unavailable. Select the text to copy it.</p>
                  ) : null}
                </div>
              )}
              {results}
            </details>
          );
        })}
      </div>
      <section className="studio-source-detail" aria-label="Result preview" hidden={empty}>
        {active ? (
          <>
            <div>
              <strong>{reference(active.source, active.item, sources, view)}</strong>
              <small data-status={active.item.status}>{status[active.item.status]}</small>
            </div>
            <pre>
              {active.item.preview ||
                (active.item.status === "unrun"
                  ? "This cell has not run."
                  : "No text preview available.")}
            </pre>
          </>
        ) : (
          <p>Click a variable or named cell to copy it, then paste it into your page.</p>
        )}
      </section>
    </>
  );
};

export const Sources = ({
  workspace,
  view,
  onClose,
}: {
  workspace: State.Workspace;
  view: string | undefined;
  onClose: () => void;
}) => {
  const shell = useShell();
  const response = useAtomValue(shell.sources);
  const refresh = useAtomRefresh(shell.sources);
  const [adding, showAdd] = useState(false);
  const list = AsyncResult.getOrElse(response, () => null);
  // One notebook has no heading of its own.
  const alone = list?.sources.length === 1 ? list.sources[0] : undefined;
  return (
    <aside
      className="studio-sources"
      id="studio-sources"
      aria-label="Results"
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          if (adding) {
            showAdd(false);
          } else {
            onClose();
          }
        }
      }}
    >
      <div className="studio-sources-header">
        {adding ? (
          <button
            type="button"
            className="studio-control studio-icon-button"
            aria-label="Back to results"
            onClick={() => showAdd(false)}
          >
            <ArrowLeftIcon />
          </button>
        ) : null}
        <strong>{adding ? "Add notebook" : "Results"}</strong>
        {alone && !adding ? <OpenIcon workspace={workspace} source={alone} /> : null}
        {adding || view === undefined ? null : (
          <button
            type="button"
            className="studio-control studio-icon-button"
            aria-label="Add notebook"
            title="Add notebook"
            onClick={() => {
              showAdd(true);
              refresh();
            }}
          >
            <PlusIcon />
          </button>
        )}
        <button
          type="button"
          className="studio-control studio-icon-button"
          aria-label="Close results"
          title="Close results"
          onClick={onClose}
        >
          <XIcon />
        </button>
      </div>
      {AsyncResult.isFailure(response) ? <p role="alert">{describeCause(response.cause)}</p> : null}
      {list && adding ? (
        <AddNotebook
          targets={list.available}
          unanswered={list.unanswered}
          workspace={workspace}
          onDone={() => {
            showAdd(false);
            refresh();
          }}
        />
      ) : null}
      {list && !adding ? (
        <Browse
          workspace={workspace}
          sources={list.sources}
          view={view}
          snippets={list.snippets.find((snippets) => snippets.view === view)}
        />
      ) : null}
      {!list && response.waiting ? <p>Reading notebooks…</p> : null}
    </aside>
  );
};
