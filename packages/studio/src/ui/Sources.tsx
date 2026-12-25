import type * as Api from "@marimo-studio/protocol/Workspace";

import { useAtomRefresh, useAtomSet, useAtomValue } from "@effect/atom-react";
import { Exit } from "effect";
import { AsyncResult } from "effect/reactivity";
import {
  ArrowLeftIcon,
  CheckIcon,
  ChevronRightIcon,
  CopyIcon,
  ExternalLinkIcon,
  NotebookIcon,
  PlusIcon,
  RefreshCwIcon,
  SearchIcon,
  XIcon,
} from "lucide-react";
import { useEffect, useState } from "react";

import type * as State from "../State.ts";

import { describeCause } from "../errors.ts";
import { useShell } from "./context.ts";

type Source = typeof Api.NotebookSource.Type;
type Item = typeof Api.SourceItem.Type;
type Target = typeof Api.SourceTarget.Type;

const filename = (path: string) => path.split(/[\\/]/).at(-1) ?? path;
const targetKey = (target: Target) => JSON.stringify([target.host_id, target.notebook_id]);
const targetName = (target: Target) => filename(target.path ?? target.name);

const targetDetail = (target: Target, targets: ReadonlyArray<Target>) => {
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
  if (peers.every((peer) => peer.host_id !== target.host_id)) {
    return target.host_id;
  }
  return peers.every((peer) => peer.notebook_id !== target.notebook_id)
    ? target.notebook_id
    : `${target.host_id} / ${target.notebook_id}`;
};

const label = (source: Source) => source.alias ?? filename(source.path ?? "Notebook");

const status = {
  ready: "Ready",
  stale: "Stale",
  running: "Running",
  unrun: "Not run",
  error: "Error",
  unknown: "Status unknown",
};

const unavailable = {
  offline: "Start this notebook to see its results.",
  unavailable:
    "The notebook's host is not answering. Pages keep their last results and reconnect once it answers.",
  ambiguous: "Several hosts serve this file. Reopen with --bind to choose one.",
  unauthorized: "The host refused Studio's token. Update the token and reopen the site.",
  forbidden: "The host does not let this token open the notebook.",
};

const reference = (alias: string | null, item: Item) => {
  const name = item.name.replaceAll("&", "&amp;").replaceAll('"', "&quot;").replaceAll("<", "&lt;");
  return item.kind === "variable"
    ? `<span${alias ? ` mo-source="${alias}"` : ""} mo-value="${name}"></span>`
    : `<marimo-cell${alias ? ` source="${alias}"` : ""} name="${name}"></marimo-cell>`;
};

const AddSource = ({
  targets,
  workspace,
  site,
  onDone,
}: {
  targets: ReadonlyArray<Target>;
  workspace: State.Workspace;
  site: boolean;
  onDone: () => void;
}) => {
  const shell = useShell();
  const add = useAtomSet(shell.addSource, { mode: "promiseExit" });
  const busy = useAtomValue(shell.addSource).waiting;
  const [choice, select] = useState<string>();
  const selected = targets.find((target) => targetKey(target) === choice);
  const [alias, name] = useState("");
  const [error, announce] = useState("");
  if (!selected) {
    return (
      <div className="studio-targets">
        <strong>Running notebooks</strong>
        {targets.length === 0 ? <p>Open another notebook in marimo to see it here.</p> : null}
        {targets.map((target) => (
          <button
            type="button"
            key={targetKey(target)}
            onClick={() => {
              announce("");
              select(targetKey(target));
              name(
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
      </div>
    );
  }
  const folder = workspace.notebook.slice(0, -"studio.toml".length);
  const local = selected.path?.startsWith(folder);
  const submit = async () => {
    if (busy) {
      return;
    }
    announce("");
    const result = await add({
      etag: workspace.etag,
      request: { alias, host_id: selected.host_id, notebook_id: selected.notebook_id },
    });
    if (Exit.isSuccess(result)) {
      onDone();
    } else {
      announce(describeCause(result.cause));
    }
  };
  const action = site ? "Add source" : "Inspect notebook";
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
        Source name
        <input
          value={alias}
          disabled={busy}
          required
          pattern="[a-z][a-z0-9\-]*"
          title="Start with a lowercase letter. Use lowercase letters, digits and dashes."
          onChange={(event) => name(event.currentTarget.value)}
        />
      </label>
      {site ? (
        <p>
          Save this name in <code>studio.toml</code>. Each page controls access in its own{" "}
          <code>view.toml</code>.
        </p>
      ) : (
        <p>
          Inspect this notebook for this session. Open a site to use multiple notebooks in a view.
        </p>
      )}
      {site && !local ? (
        <details>
          <summary>Reopen with a binding for this external notebook</summary>
          <code>
            --bind {alias} {selected.host_id} {selected.notebook_id}
          </code>
        </details>
      ) : null}
      {error ? <p role="alert">{error}</p> : null}
      <button className="studio-control" type="submit" disabled={busy}>
        {busy ? "Adding…" : action}
      </button>
    </form>
  );
};

const keyOf = (source: Source, item: Item) => JSON.stringify([source.alias, item.kind, item.name]);

const Browse = ({
  sources,
  view,
  site,
}: {
  sources: ReadonlyArray<Source>;
  view: string | undefined;
  site: boolean;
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

  const query = filter.trim().toLowerCase();
  const groups = sources
    .map((source) => {
      const matched = label(source).toLowerCase().includes(query);
      const items = source.items.filter(
        (item) => matched || item.name.toLowerCase().includes(query),
      );
      return { source, items, matched };
    })
    .filter(({ items, matched }) => matched || items.length > 0);
  const active = groups
    .flatMap(({ source, items }) => items.map((item) => ({ source, item })))
    .find(({ source, item }) => keyOf(source, item) === selection);
  return (
    <>
      <label className="studio-source-filter">
        <SearchIcon aria-hidden />
        <input
          type="search"
          aria-label="Filter sources"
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
          const path = source.target?.path ?? source.path;
          const file = source.alias && path ? filename(path) : null;
          const grant = `[sources.${source.alias}]\ncapabilities = ["values"]`;
          const grantResult = feedback?.text === grant ? feedback : undefined;
          return (
            <details open key={source.alias ?? ""} className="studio-source-group">
              <summary title={path ?? source.target?.name ?? title}>
                <ChevronRightIcon aria-hidden />
                <strong>{title}</strong>
                {file && file.replace(/\.[^.]+$/, "").toLowerCase() !== title ? (
                  <small>{file}</small>
                ) : null}
                {source.editor ? (
                  <a
                    className="studio-control studio-icon-button"
                    href={source.editor}
                    aria-label={`Open ${title} in marimo`}
                    title="Open in marimo"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <ExternalLinkIcon aria-hidden />
                  </a>
                ) : null}
              </summary>
              {site && view && !source.views.includes(view) ? (
                <div className="studio-source-grant">
                  Add to <code>{view}/view.toml</code> to read values.
                  <pre>{grant}</pre>
                  <button type="button" className="studio-control" onClick={() => void copy(grant)}>
                    <CopyIcon aria-hidden />
                    {grantResult?.copied ? "Copied" : "Copy grant"}
                  </button>
                  {grantResult && !grantResult.copied ? (
                    <p role="alert">Clipboard unavailable. Select the grant to copy it.</p>
                  ) : null}
                </div>
              ) : null}
              {source.status !== "connected" ? <p>{unavailable[source.status]}</p> : null}
              {source.status === "connected" && items.length === 0 ? (
                <p>No named cells or variables yet.</p>
              ) : null}
              {(["variable", "cell"] as const).map((kind) => {
                const entries = items.filter((item) => item.kind === kind);
                return entries.length === 0 ? null : (
                  <section key={kind}>
                    <h3>{kind === "variable" ? "Variables" : "Named cells"}</h3>
                    {entries.map((item) => {
                      const key = keyOf(source, item);
                      const html = reference(source.alias, item);
                      const result = feedback?.text === html ? feedback : undefined;
                      return (
                        <div key={key}>
                          <button
                            type="button"
                            className="studio-source-item"
                            aria-label={`${title} ${kind} ${item.name}, ${status[item.status]}, Copy HTML`}
                            data-selected={key === selection}
                            onMouseEnter={() => select(key)}
                            onFocus={() => select(key)}
                            onClick={() => {
                              select(key);
                              void copy(html);
                            }}
                          >
                            <code>{item.name}</code>
                            {item.status === "ready" ? null : (
                              <small data-status={item.status}>{status[item.status]}</small>
                            )}
                            {result?.copied ? (
                              <span className="studio-source-copied">
                                <CheckIcon aria-hidden /> Copied
                              </span>
                            ) : (
                              <span className="studio-source-copy" aria-hidden>
                                <CopyIcon /> <span>Copy HTML</span>
                              </span>
                            )}
                          </button>
                          {result && !result.copied ? (
                            <div className="studio-source-manual" role="alert">
                              Clipboard unavailable. Select the HTML to copy it.
                              <pre>{html}</pre>
                            </div>
                          ) : null}
                        </div>
                      );
                    })}
                  </section>
                );
              })}
            </details>
          );
        })}
      </div>
      <section className="studio-source-detail" aria-label="Result preview">
        {active ? (
          <>
            <div>
              <strong>
                {label(active.source)} / {active.item.name}
              </strong>
              <small data-status={active.item.status}>{status[active.item.status]}</small>
            </div>
            <pre>
              {active.item.preview ||
                (active.item.status === "unrun"
                  ? "Run the cell to see its result."
                  : "No text preview available.")}
            </pre>
          </>
        ) : (
          <p>Click a variable or named cell to copy its HTML.</p>
        )}
      </section>
    </>
  );
};

export const Sources = ({
  workspace,
  view,
  site,
  onClose,
}: {
  workspace: State.Workspace;
  view: string | undefined;
  site: boolean;
  onClose: () => void;
}) => {
  const shell = useShell();
  const response = useAtomValue(shell.sources);
  const refresh = useAtomRefresh(shell.sources);
  const [adding, showAdd] = useState(false);
  const list = AsyncResult.getOrElse(response, () => null);
  return (
    <aside
      className="studio-sources"
      id="studio-sources"
      aria-label="Notebook sources"
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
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
            aria-label="Back to sources"
            onClick={() => showAdd(false)}
          >
            <ArrowLeftIcon />
          </button>
        ) : null}
        <strong>{adding ? "Add source" : "Sources"}</strong>
        <button
          type="button"
          className="studio-control studio-icon-button"
          aria-label="Refresh sources"
          title="Refresh sources"
          onClick={refresh}
        >
          <RefreshCwIcon />
        </button>
        {adding ? null : (
          <button
            type="button"
            className="studio-control studio-icon-button"
            aria-label="Add source"
            title="Add source"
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
          aria-label="Close sources"
          title="Close sources"
          onClick={onClose}
        >
          <XIcon />
        </button>
      </div>
      {AsyncResult.isFailure(response) ? <p role="alert">{describeCause(response.cause)}</p> : null}
      {list && adding ? (
        <AddSource
          targets={list.available}
          workspace={workspace}
          site={site}
          onDone={() => {
            showAdd(false);
            refresh();
          }}
        />
      ) : null}
      {list && !adding ? <Browse sources={list.sources} view={view} site={site} /> : null}
      {!list && response.waiting ? <p>Reading notebooks…</p> : null}
    </aside>
  );
};
