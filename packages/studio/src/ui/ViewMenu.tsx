import type { FormEvent } from "react";

import { useAtomSet } from "@effect/atom-react";
import * as View from "@marimo-studio/protocol/View";
import { Exit } from "effect";
import { CheckIcon, PencilIcon, PlusIcon, StarIcon, Trash2Icon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import type * as Workspace from "../Workspace.ts";
import type { Notice } from "./Notice.tsx";

import * as State from "../State.ts";
import { useShell } from "./context.ts";
import { MenuChevron } from "./icons.tsx";
import { NoticeActions } from "./Notice.tsx";
import { viewFailure } from "./notices.ts";
import { useDisclosureMenu } from "./useDisclosureMenu.ts";
import { isViewName } from "./useViewDraft.ts";
import { VIEW_NAME_RULE, ViewNameInput } from "./ViewNameInput.tsx";

type Panel =
  | { readonly kind: "list" }
  | { readonly kind: "rename"; readonly view: State.View }
  | { readonly kind: "remove"; readonly view: State.View };

const BUILD_LABELS = {
  unbuilt: "Not built",
  running: "Building",
  succeeded: "Built",
  failed: "Build failed",
  removed: "Removed from disk",
} as const satisfies Record<State.BuildStatus["kind"], string>;

const POPOVER_VIEWPORT_GAP = 8;
const TOP_LAYER = "showPopover" in HTMLElement.prototype && "hidePopover" in HTMLElement.prototype;

const positionPopover = (popover: HTMLElement, trigger: HTMLElement): void => {
  const anchor = trigger.getBoundingClientRect();
  popover.style.setProperty("--studio-view-menu-top", `${anchor.bottom + 6}px`);
  popover.style.setProperty("--studio-view-menu-left", `${anchor.left}px`);
  const width = popover.getBoundingClientRect().width;
  const left = Math.max(
    POPOVER_VIEWPORT_GAP,
    Math.min(anchor.left, globalThis.innerWidth - width - POPOVER_VIEWPORT_GAP),
  );
  popover.style.setProperty("--studio-view-menu-left", `${left}px`);
};

const MessageLine = ({ notice }: { notice: Notice | undefined }) =>
  notice === undefined ? null : (
    <p
      className="studio-form-message"
      data-state={notice.state}
      role={notice.state === "error" ? "alert" : "status"}
    >
      {notice.text}
      <NoticeActions notice={notice} />
    </p>
  );

/**
 * The view switcher: every view with its provider, default flag, build, and
 * revision, and the commands that create, rename, set the default, and
 * remove views.
 */
export const ViewMenu = ({
  records,
  shown,
  onChoose,
  onNewView,
}: {
  records: State.State;
  shown: State.View;
  onChoose: (name: string) => void;
  onNewView: () => void;
}) => {
  const shell = useShell();
  const update = useAtomSet(shell.updateView, { mode: "promiseExit" });
  const remove = useAtomSet(shell.deleteView, { mode: "promiseExit" });
  const details = useRef<HTMLDetailsElement>(null);
  const trigger = useRef<HTMLElement>(null);
  const popover = useRef<HTMLDivElement>(null);
  const [panel, setPanel] = useState<Panel>({ kind: "list" });
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>();
  const [name, setName] = useState("");
  const views = State.views(records);

  const sync = useCallback((open: boolean) => {
    const element = popover.current;
    const anchor = trigger.current;
    if (!element || !anchor || !TOP_LAYER) {
      return;
    }
    if (!open) {
      if (element.matches(":popover-open")) {
        element.hidePopover();
      }
      return;
    }
    if (!element.matches(":popover-open")) {
      element.showPopover();
    }
    positionPopover(element, anchor);
  }, []);
  const menu = useDisclosureMenu({
    detailsRef: details,
    triggerRef: trigger,
    dismissible: !busy,
    onToggle: (open) => {
      sync(open);
      if (!open) {
        setPanel({ kind: "list" });
        setNotice(undefined);
      }
    },
  });
  useEffect(() => {
    const reposition = () => {
      if (details.current?.open) {
        sync(true);
      }
    };
    globalThis.addEventListener("resize", reposition);
    return () => globalThis.removeEventListener("resize", reposition);
  }, [sync]);
  useEffect(() => {
    if (details.current?.open) {
      sync(true);
    }
  }, [panel, sync]);

  const close = () => {
    details.current?.removeAttribute("open");
    sync(false);
    trigger.current?.focus();
  };
  const open = (next: Panel) => {
    setNotice(undefined);
    setPanel(next);
    if (next.kind === "rename") {
      setName(next.view.name);
    }
  };

  const run = async <A,>(
    attempt: () => Promise<Exit.Exit<A, Workspace.CommandError>>,
    retry: (view: State.View) => void,
    done: (value: A) => void,
  ) => {
    setBusy(true);
    setNotice(undefined);
    const exit = await attempt();
    setBusy(false);
    if (Exit.isSuccess(exit)) {
      done(exit.value);
    } else {
      setNotice(viewFailure(exit.cause, retry));
    }
  };
  const rename = (view: State.View, to: string) =>
    void run(
      () => update({ view, request: { name: View.ViewName.make(to) } }),
      (current) => {
        setPanel({ kind: "rename", view: current });
        rename(current, to);
      },
      (renamed) => {
        if (view.name === shown.name) {
          onChoose(renamed.name);
        }
        setPanel({ kind: "list" });
        close();
      },
    );
  const makeDefault = (view: State.View) =>
    void run(
      () => update({ view, request: { default: true } }),
      makeDefault,
      () => undefined,
    );
  const removeView = (view: State.View) =>
    void run(
      () => remove(view),
      (current) => {
        setPanel({ kind: "remove", view: current });
        removeView(current);
      },
      () => {
        if (view.name === shown.name) {
          onChoose("");
        }
        setPanel({ kind: "list" });
        close();
      },
    );

  const list = (
    <>
      <strong className="studio-menu-heading">Switch view</strong>
      <div className="studio-view-list" role="group" aria-label="Views">
        {views.map((view) => {
          const build = State.buildStatus(State.build(records, view.name));
          const current = view.name === shown.name;
          return (
            <div key={view.name} className="studio-view-row">
              <button
                type="button"
                className="studio-menu-item studio-view-option"
                aria-current={current ? "page" : undefined}
                aria-label={view.default ? `${view.name}, default` : view.name}
                aria-describedby={`studio-view-facts-${view.name}`}
                onClick={() => {
                  close();
                  onChoose(view.name);
                }}
              >
                <CheckIcon className="studio-menu-check" strokeWidth={2} aria-hidden="true" />
                <span className="studio-view-label">
                  <span className="studio-view-name-text" title={view.name}>
                    {view.name}
                  </span>
                  {view.default ? <small className="studio-view-default">Default</small> : null}
                </span>
                <span
                  id={`studio-view-facts-${view.name}`}
                  className="studio-view-facts"
                  data-build={build.kind}
                  title={view.revision ?? "Not published"}
                >
                  <span>{view.provider}</span>{" "}
                  <span className="studio-view-build">
                    {build.kind === "running" && build.activity === "downloading"
                      ? "Downloading"
                      : BUILD_LABELS[build.kind]}
                  </span>{" "}
                  <span className="studio-visually-hidden">{view.revision ?? "Not published"}</span>
                </span>
              </button>
              <span className="studio-view-row-actions">
                {view.default ? null : (
                  <button
                    type="button"
                    className="studio-view-action"
                    aria-label={`Make ${view.name} the default view`}
                    title={`Make ${view.name} the default view`}
                    disabled={busy}
                    onClick={() => makeDefault(view)}
                  >
                    <StarIcon className="studio-view-action-icon" aria-hidden="true" />
                    <span aria-hidden="true">Default</span>
                  </button>
                )}
                <button
                  type="button"
                  className="studio-view-action"
                  aria-label={`Rename ${view.name} view`}
                  title={`Rename ${view.name} view`}
                  disabled={busy}
                  onClick={() => open({ kind: "rename", view })}
                >
                  <PencilIcon className="studio-view-action-icon" aria-hidden="true" />
                  <span aria-hidden="true">Rename</span>
                </button>
                {views.length > 1 ? (
                  <button
                    type="button"
                    className="studio-view-action"
                    data-kind="remove"
                    aria-label={`Remove ${view.name} view`}
                    title={`Remove ${view.name} view`}
                    disabled={busy}
                    onClick={() => open({ kind: "remove", view })}
                  >
                    <Trash2Icon className="studio-view-action-icon" aria-hidden="true" />
                    <span aria-hidden="true">Remove</span>
                  </button>
                ) : null}
              </span>
            </div>
          );
        })}
      </div>
      <MessageLine notice={notice} />
      <div className="studio-view-actions">
        <button
          type="button"
          className="studio-menu-item studio-new-view"
          onClick={() => {
            close();
            onNewView();
          }}
        >
          <PlusIcon className="studio-menu-item-icon" strokeWidth={1.75} aria-hidden="true" />
          <span>New view</span>
        </button>
      </div>
    </>
  );

  let content = list;
  if (panel.kind === "rename") {
    const submit = (event: FormEvent) => {
      event.preventDefault();
      if (isViewName(name) && name !== panel.view.name) {
        rename(panel.view, name);
      }
    };
    content = (
      <form
        className="studio-rename-view"
        aria-labelledby="studio-rename-view-title"
        onSubmit={submit}
      >
        <strong id="studio-rename-view-title">Rename {panel.view.name}</strong>
        <p className="studio-remove-view-detail">
          The view moves to a new folder and its page to a new address.
        </p>
        <label className="studio-rename-view-field" htmlFor="studio-rename-view-name">
          <span>New name</span>
          <ViewNameInput
            id="studio-rename-view-name"
            aria-describedby="studio-rename-view-hint"
            disabled={busy}
            value={name}
            ref={(input) => input?.focus()}
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <p id="studio-rename-view-hint" className="studio-remove-view-detail">
          {VIEW_NAME_RULE}
        </p>
        <MessageLine notice={notice} />
        <div className="studio-form-actions">
          <button
            type="button"
            className="studio-control"
            disabled={busy}
            onClick={() => open({ kind: "list" })}
          >
            Cancel
          </button>
          <button
            type="submit"
            className="studio-control studio-primary-action"
            disabled={busy || !isViewName(name) || name === panel.view.name}
          >
            {busy ? "Renaming…" : "Rename"}
          </button>
        </div>
      </form>
    );
  } else if (panel.kind === "remove") {
    const replacement = panel.view.default
      ? views.find((view) => view.name !== panel.view.name)?.name
      : undefined;
    content = (
      <section
        className="studio-remove-view-confirm"
        aria-labelledby="studio-remove-view-title"
        aria-busy={busy}
      >
        <strong id="studio-remove-view-title">Remove view?</strong>
        <p className="studio-remove-view-detail">
          This permanently deletes the <strong>{panel.view.name}</strong> view and its files.
        </p>
        {replacement ? (
          <p className="studio-remove-view-detail">
            Another view, such as <strong>{replacement}</strong>, becomes the default.
          </p>
        ) : null}
        <MessageLine notice={notice} />
        <div className="studio-form-actions">
          <button
            type="button"
            className="studio-control"
            disabled={busy}
            onClick={() => open({ kind: "list" })}
          >
            Cancel
          </button>
          <button
            type="button"
            className="studio-control studio-danger-action"
            disabled={busy}
            ref={(button) => button?.focus()}
            onClick={() => removeView(panel.view)}
          >
            {busy ? "Removing…" : "Remove"}
          </button>
        </div>
      </section>
    );
  }

  return (
    <details
      ref={menu.detailsRef}
      className="studio-menu studio-view-menu"
      data-studio-disclosure-menu
      data-panel={panel.kind}
      onToggle={menu.onToggle}
      onKeyDown={menu.onKeyDown}
    >
      <summary
        ref={menu.triggerRef}
        className="studio-control studio-menu-trigger"
        aria-label={`Switch view: ${shown.name}`}
      >
        <span>{shown.name}</span>
        <MenuChevron />
      </summary>
      <div ref={popover} className="studio-menu-popover" popover={TOP_LAYER ? "manual" : undefined}>
        <div className="studio-view-menu-scroll">{content}</div>
      </div>
    </details>
  );
};
