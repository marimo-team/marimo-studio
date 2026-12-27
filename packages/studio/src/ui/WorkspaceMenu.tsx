import type { LucideIcon } from "lucide-react";

import { useAtomSet } from "@effect/atom-react";
import { Exit } from "effect";
import {
  Code2Icon,
  Columns3Icon,
  EyeIcon,
  LayoutTemplateIcon,
  MoveIcon,
  NotebookTabsIcon,
  RotateCcwIcon,
} from "lucide-react";
import { useState } from "react";

import type * as State from "../State.ts";

import * as Layout from "../Layout.ts";
import { useShell } from "./context.ts";
import { MoreIcon, PopoutIcon } from "./icons.tsx";
import { useDisclosureMenu } from "./useDisclosureMenu.ts";

const ACTION_ICONS = {
  arrange: MoveIcon,
  equalize: Columns3Icon,
  reset: RotateCcwIcon,
  workspace: LayoutTemplateIcon,
} as const satisfies Readonly<Record<Layout.Action, LucideIcon>>;

const MODES = [
  { mode: "notebook", label: "Notebook beside View", Icon: NotebookTabsIcon },
  { mode: "preview", label: "Focus View", Icon: EyeIcon },
  { mode: "source", label: "Focus Source", Icon: Code2Icon },
] as const;

const closeParentMenu = (element: HTMLElement) =>
  element.closest("details")?.removeAttribute("open");

/**
 * The workspace options: a link that opens the shown view in a tab, the
 * editor layouts, and the arrangement actions. The link is a launch the menu
 * issues each time it opens, since a launch link opens its view once.
 */
export const WorkspaceMenu = ({
  layout,
  available,
  view,
  previewVisible,
  onLayout,
}: {
  layout: Layout.Layout;
  available: ReadonlySet<Layout.Surface>;
  view: State.View;
  previewVisible: boolean;
  onLayout: (layout: Layout.Layout) => void;
}) => {
  const shell = useShell();
  const launch = useAtomSet(shell.launchView, { mode: "promiseExit" });
  const [tab, setTab] = useState<{ readonly view: string; readonly url: string } | null>(null);
  const menu = useDisclosureMenu({
    onToggle: (open) => {
      setTab(null);
      if (!open || view.revision === null) {
        return;
      }
      void launch(view).then((exit) => {
        if (Exit.isSuccess(exit)) {
          setTab({ view: exit.value.view, url: exit.value.url });
        }
      });
    },
  });
  const link = tab?.view === view.name ? tab.url : undefined;
  return (
    <details
      ref={menu.detailsRef}
      className="studio-menu studio-workspace-menu"
      data-studio-disclosure-menu
      data-active={layout.arranging || undefined}
      data-arranging={layout.arranging || undefined}
      onKeyDown={menu.onKeyDown}
      onToggle={menu.onToggle}
    >
      <summary
        ref={menu.triggerRef}
        className="studio-control studio-menu-trigger studio-icon-button studio-toolbar-action"
        aria-label="Workspace options"
      >
        <MoreIcon />
      </summary>
      <div className="studio-menu-popover studio-workspace-popover">
        <div className="studio-overflow-preview" hidden={!previewVisible}>
          <a
            className="studio-menu-item studio-overflow-popout"
            href={link}
            aria-disabled={link === undefined}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(event) => {
              if (link === undefined) {
                event.preventDefault();
              } else {
                setTab(null);
                closeParentMenu(event.currentTarget);
              }
            }}
          >
            <PopoutIcon />
            <span>Open preview in new tab</span>
          </a>
          <div className="studio-menu-separator" />
        </div>
        <strong className="studio-menu-heading">Editor layout</strong>
        <div className="studio-layout-commands" role="group" aria-label="Editor layout">
          {MODES.values()
            .filter(({ mode }) => available.has(mode))
            .map(({ mode, label, Icon }) => (
              <button
                key={mode}
                type="button"
                className="studio-menu-item"
                aria-pressed={layout.mode === mode}
                onClick={(event) => {
                  onLayout(Layout.selectMode(layout, available, mode));
                  closeParentMenu(event.currentTarget);
                }}
              >
                <Icon className="studio-menu-item-icon" aria-hidden />
                <span>{label}</span>
              </button>
            ))
            .toArray()}
        </div>
        <strong className="studio-menu-heading">Workspace</strong>
        {Layout.ACTIONS.map((group, index) => (
          <div key={group[0]?.action} className="studio-menu-action-group">
            {index > 0 ? <div className="studio-menu-separator" /> : null}
            {group.map((item) => {
              const Icon = ACTION_ICONS[item.action];
              return (
                <button
                  key={item.action}
                  type="button"
                  className="studio-menu-item"
                  aria-current={
                    item.action === "workspace" && layout.mode === "workspace" ? "true" : undefined
                  }
                  aria-pressed={item.action === "arrange" ? layout.arranging : undefined}
                  onClick={(event) => {
                    onLayout(Layout.apply(layout, available, item.action));
                    closeParentMenu(event.currentTarget);
                  }}
                >
                  <Icon className="studio-menu-item-icon" aria-hidden />
                  <span>{item.label}</span>
                </button>
              );
            })}
          </div>
        ))}
      </div>
    </details>
  );
};
