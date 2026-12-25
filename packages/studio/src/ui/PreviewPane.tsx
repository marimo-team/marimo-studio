import { useAtom, useAtomValue } from "@effect/atom-react";
import * as Entry from "@marimo-studio/protocol/Entry";
import { Option, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { useLayoutEffect, useRef } from "react";

import * as Preview from "../Preview.ts";
import * as State from "../State.ts";
import { relationship } from "./BuildDetails.tsx";
import { useShell } from "./context.ts";
import { Diagnostic } from "./Diagnostic.tsx";

/** What the preview reports over or instead of its frame. */
type Status =
  | { readonly kind: "progress"; readonly heading: string; readonly message: string }
  | {
      readonly kind: "failed";
      readonly heading: string;
      readonly message: string;
      readonly diagnostics: ReadonlyArray<State.Diagnostic>;
      readonly retry: boolean;
    };

const statusOf = (
  view: State.View,
  build: State.BuildStatus,
  model: Preview.Model,
): Status | null => {
  const rendered = model.shown !== null;
  if (model.phase.kind === "failed") {
    return {
      kind: "failed",
      heading: rendered ? "The preview could not update" : "The preview could not open",
      message: model.phase.message,
      diagnostics: [],
      retry: true,
    };
  }
  if (build.kind === "removed") {
    return {
      kind: "failed",
      heading: "The view's folder was removed",
      message: relationship(build, view.revision !== null),
      diagnostics: State.diagnostics(build),
      retry: false,
    };
  }
  if (build.kind === "failed") {
    return {
      kind: "failed",
      heading: view.revision !== null ? "The latest build failed" : "The view could not build",
      message: relationship(build, view.revision !== null),
      diagnostics: State.diagnostics(build),
      retry: false,
    };
  }
  if (build.kind === "running") {
    return {
      kind: "progress",
      heading: rendered ? "Updating preview" : "Preparing preview",
      message: relationship(build, view.revision !== null),
    };
  }
  if (rendered && model.phase.kind !== "idle") {
    return { kind: "progress", heading: "Updating preview", message: "Opening the saved page." };
  }
  if (!rendered) {
    return {
      kind: "progress",
      heading: "Preparing preview",
      message: view.revision === null ? relationship(build, false) : `Opening ${view.name}`,
    };
  }
  return null;
};

const StatusPanel = ({
  status,
  rendered,
  onRetry,
  onOpen,
}: {
  status: Status;
  rendered: boolean;
  onRetry: () => void;
  onOpen: (location: State.SourceLocation) => void;
}) => {
  const failed = status.kind === "failed";
  return (
    <div className="studio-preview-status-panel" data-rendered={rendered}>
      <div role={failed ? "alert" : "status"}>
        <div className="studio-preview-status-heading">
          {failed ? null : (
            <span role="progressbar" aria-label={status.message}>
              <span className="studio-view-loading-indicator" aria-hidden="true" />
            </span>
          )}
          <strong>{status.heading}</strong>
        </div>
        {failed
          ? status.diagnostics.map((diagnostic, index) => (
              <Diagnostic
                key={`${diagnostic.code}:${index}`}
                diagnostic={diagnostic}
                onOpen={onOpen}
              />
            ))
          : null}
        <p className="studio-preview-activity" title={status.message}>
          {status.message}
        </p>
        {failed && status.retry ? (
          <button type="button" className="studio-control" onClick={onRetry}>
            Retry preview
          </button>
        ) : null}
      </div>
    </div>
  );
};

const PageDiagnostic = Schema.Struct({
  code: Schema.String,
  message: Schema.String,
  hint: Schema.optional(Schema.String),
  severity: Schema.Literals(["error", "warning"]),
  scope: Schema.Literals(["runtime", "page", "cell", "output", "value"]),
  source: Schema.optional(Schema.String),
  target: Schema.optional(Schema.String),
  location: Schema.optional(
    Schema.Struct({ url: Schema.String, line: Schema.Number, column: Schema.Number }),
  ),
});

const decodePageDiagnostics = Schema.decodeUnknownOption(
  Schema.Struct({
    type: Schema.Literal(Entry.PAGE_DIAGNOSTICS),
    revision: Schema.String,
    diagnostics: Schema.Array(PageDiagnostic),
  }),
);

/**
 * Where in view `view`'s source a page script raised an error: the path of
 * the page's URL below the view's root on the frame's origin. A URL that
 * names a folder names its `index.html`. `frame` is the launch link the
 * frame opened: the launch page of an origin that serves the view at
 * `/<view>/`, or, relative to the shell's document, the view's root itself.
 */
const sourceOf = (
  location: Entry.PageDiagnostic["location"],
  frame: string,
  view: string,
): State.SourceLocation | null => {
  if (location === undefined || location.line < 1) {
    return null;
  }
  const link = new URL(frame, document.baseURI);
  const name = `/${encodeURIComponent(view)}/`;
  const root = link.pathname.endsWith(name) ? link.pathname : name;
  const url = new URL(location.url, link);
  if (url.origin !== link.origin || !url.pathname.startsWith(root)) {
    return null;
  }
  const path = decodeURIComponent(url.pathname.slice(root.length));
  return {
    path: path === "" || path.endsWith("/") ? `${path}index.html` : path,
    line: location.line,
    column: Math.max(location.column, 1),
  };
};

/** A page's problem as the shell shows a diagnostic, naming the host it concerns. */
export const pageDiagnostic = (
  diagnostic: Entry.PageDiagnostic,
  frame: string,
  view: string,
): State.Diagnostic => {
  const { target, message } = diagnostic;
  return {
    code: diagnostic.code,
    severity: diagnostic.severity,
    message:
      target === undefined || target === "" || message.includes(target)
        ? message
        : `${target}: ${message}`,
    hint: diagnostic.hint ?? "",
    source: sourceOf(diagnostic.location, frame, view),
  };
};

/** The problems the page on screen reports, below its frame. */
const PageProblems = ({
  diagnostics,
  onOpen,
}: {
  diagnostics: ReadonlyArray<State.Diagnostic>;
  onOpen: (location: State.SourceLocation) => void;
}) => {
  if (diagnostics.length === 0) {
    return null;
  }
  const count = diagnostics.length;
  return (
    <details className="studio-page-problems" open aria-label="Page problems">
      <summary>
        The page reports {count} {count === 1 ? "problem" : "problems"}
      </summary>
      <div className="studio-page-problems-list">
        {diagnostics.map((diagnostic, index) => (
          <Diagnostic
            key={`${diagnostic.code}:${diagnostic.message}:${index}`}
            diagnostic={diagnostic}
            onOpen={onOpen}
          />
        ))}
      </div>
    </details>
  );
};

const decodeViewShown = Schema.decodeUnknownOption(
  Schema.Struct({
    type: Schema.Literal(Entry.VIEW_SHOWN),
    view: Schema.String,
    revision: Schema.String,
  }),
);

const isControlsSent = Schema.is(Schema.Struct({ type: Schema.Literal(Entry.CONTROLS_SENT) }));

/** Tell the page in `frame` that its frame is the one on screen. */
const announceShown = (frame: HTMLIFrameElement) => {
  const message: Entry.FrameShown = { type: Entry.FRAME_SHOWN };
  frame.contentWindow?.postMessage(message, new URL(frame.src).origin);
};

/**
 * Whether a message from `origin` may come from a page in the frame showing
 * `url`: the frame's own origin, or another port of its scheme and host,
 * which every view origin of one Studio shares.
 */
const fromViews = (origin: string, url: string) => {
  const { protocol, hostname, origin: own } = new URL(url);
  return origin === own || origin.startsWith(`${protocol}//${hostname}:`);
};

const Frames = ({
  view,
  build,
  preview,
  onOpen,
  onShow,
  onControls,
}: {
  view: State.View;
  build: State.BuildStatus;
  preview: Preview.Interface;
  onOpen: (location: State.SourceLocation) => void;
  onShow: (view: string) => void;
  onControls: () => void;
}) => {
  const shell = useShell();
  const [problems, setProblems] = useAtom(shell.page(view.name));
  const model = useAtomValue(preview.model);
  const status = statusOf(view, build, model);
  const elements = useRef(new Map<number, HTMLIFrameElement>());
  useLayoutEffect(() => {
    const follow = (event: MessageEvent) => {
      const entry = [...elements.current].find(
        ([, element]) => element.contentWindow === event.source,
      );
      if (!entry || !fromViews(event.origin, entry[1].src)) {
        return;
      }
      if (isControlsSent(event.data)) {
        onControls();
        return;
      }
      const [key, frame] = entry;
      const reported = decodePageDiagnostics(event.data);
      if (Option.isSome(reported)) {
        if (key === model.shown?.key && event.origin === new URL(frame.src).origin) {
          setProblems(reported.value.diagnostics);
        }
        return;
      }
      const shown = decodeViewShown(event.data);
      if (Option.isNone(shown)) {
        return;
      }
      if (key === model.shown?.key) {
        // A page that loads inside the visible frame, after a link or a
        // reload, is on screen from its first message.
        announceShown(frame);
      }
      if (shown.value.view === view.name && event.origin === new URL(frame.src).origin) {
        if (
          model.phase.kind === "loading" &&
          shown.value.revision === model.phase.frame.revision &&
          shown.value.revision === view.revision
        ) {
          preview.shown(key);
        }
      } else if (key === model.shown?.key) {
        onShow(shown.value.view);
      }
    };
    window.addEventListener("message", follow);
    return () => window.removeEventListener("message", follow);
  }, [onShow, onControls, preview, setProblems, view.name, view.revision, model]);
  const shownKey = model.shown?.key;
  useLayoutEffect(() => {
    // The page in the frame now on screen reports its own problems.
    setProblems([]);
    const frame = shownKey === undefined ? undefined : elements.current.get(shownKey);
    if (frame !== undefined) {
      announceShown(frame);
    }
  }, [setProblems, shownKey]);
  const frameUrl = model.shown?.url;
  return (
    <>
      {Preview.frames(model).map((frame) => (
        <iframe
          key={frame.key}
          ref={(element) => {
            if (element === null) {
              elements.current.delete(frame.key);
            } else {
              elements.current.set(frame.key, element);
            }
          }}
          src={frame.url}
          title={`${view.name} view`}
          data-preview-frame=""
          data-preview-view={view.name}
          data-preview-revision={frame.revision}
          data-loading={frame !== model.shown || undefined}
          aria-hidden={frame !== model.shown || undefined}
          inert={frame !== model.shown}
        />
      ))}
      {status === null && frameUrl !== undefined ? (
        <PageProblems
          diagnostics={problems
            // The page's own notice shows its `runtime` diagnostics.
            .filter((problem) => problem.scope !== "runtime")
            .map((problem) => pageDiagnostic(problem, frameUrl, view.name))}
          onOpen={onOpen}
        />
      ) : null}
      {status === null ? null : (
        <StatusPanel
          status={status}
          rendered={model.shown !== null}
          onRetry={preview.retry}
          onOpen={onOpen}
        />
      )}
    </>
  );
};

/**
 * The shown view's page in preview frames, with the build's progress or
 * failure over the last page that built.
 */
export const PreviewPane = ({
  records,
  view,
  onOpen,
  onShow,
  onControls,
}: {
  records: State.State;
  view: State.View;
  onOpen: (location: State.SourceLocation) => void;
  /** A preview frame shows the page of view `view`. */
  onShow: (view: string) => void;
  /** A control value a preview page sent reached the runtime. */
  onControls: () => void;
}) => {
  const shell = useShell();
  const preview = useAtomValue(shell.preview(view.name));
  const build = State.buildStatus(State.build(records, view.name));
  return (
    <div className="studio-pane-content studio-preview-content">
      {AsyncResult.isSuccess(preview) ? (
        <Frames
          view={view}
          build={build}
          preview={preview.value}
          onOpen={onOpen}
          onShow={onShow}
          onControls={onControls}
        />
      ) : null}
    </div>
  );
};
