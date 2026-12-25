import { useAtomSet } from "@effect/atom-react";
import { Exit } from "effect";
import { Columns3Icon, RotateCcwIcon, SlidersHorizontalIcon } from "lucide-react";
import { useState } from "react";

import type * as State from "../State.ts";

import * as Commands from "../Commands.ts";
import * as Layout from "../Layout.ts";
import { useShell } from "./context.ts";
import { MoreIcon, PopoutIcon } from "./icons.tsx";
import { useDisclosureMenu } from "./useDisclosureMenu.ts";

const bindStudioLink = (link: HTMLAnchorElement | null) =>
  link ? Commands.listen({ openStudioTab: () => link.click() }) : undefined;

const closeParentMenu = (element: HTMLElement) =>
  element.closest("details")?.removeAttribute("open");

/** A preview launch link is single-use, so each opening requests a fresh link. */
export const WorkspaceMenu = ({
  docked,
  layout,
  available,
  view,
  geometry,
  onLayout,
}: {
  docked: boolean;
  layout: Layout.Layout;
  available: ReadonlySet<Layout.Surface>;
  view: State.View;
  geometry: Layout.Geometry;
  onLayout: (layout: Layout.Layout) => void;
}) => {
  const shell = useShell();
  const launch = useAtomSet(shell.launchView, { mode: "promiseExit" });
  const [tab, setTab] = useState<{ readonly view: string; readonly url: string } | null>(null);
  const menu = useDisclosureMenu({
    onToggle: (open) => {
      setTab(null);
      if (!open || view.revision === null || !geometry.panes.has("preview")) {
        return;
      }
      void launch(view).then((exit) => {
        if (Exit.isSuccess(exit)) {
          setTab({ view: exit.value.view, url: exit.value.url });
        }
      });
    },
  });
  const apply = (action: Layout.Action) => {
    onLayout(Layout.apply(layout, available, action));
    menu.close();
  };
  const link = tab?.view === view.name ? tab.url : undefined;
  return (
    <details
      ref={menu.detailsRef}
      className="studio-menu studio-workspace-menu"
      data-studio-disclosure-menu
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
        {docked ? (
          <a
            ref={bindStudioLink}
            className="studio-menu-item studio-overflow-popout"
            href={`?${new URLSearchParams({ view: view.name })}`}
            target="_blank"
            rel="noopener noreferrer"
            title={Commands.hint(Commands.catalog.openStudioTab)}
            onClick={menu.close}
          >
            <PopoutIcon />
            <span>{Commands.catalog.openStudioTab.label}</span>
          </a>
        ) : null}
        <div className="studio-overflow-preview" hidden={!geometry.panes.has("preview")}>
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
        {!geometry.compact && !layout.arranging ? (
          <button type="button" className="studio-menu-item" onClick={() => apply("arrange")}>
            <SlidersHorizontalIcon className="studio-menu-item-icon" aria-hidden />
            Arrange panes
          </button>
        ) : null}
        {geometry.dividers.length > 0 ? (
          <button type="button" className="studio-menu-item" onClick={() => apply("equalize")}>
            <Columns3Icon className="studio-menu-item-icon" aria-hidden />
            Equalize split sizes
          </button>
        ) : null}
        <button type="button" className="studio-menu-item" onClick={() => apply("reset")}>
          <RotateCcwIcon className="studio-menu-item-icon" aria-hidden />
          Reset layout
        </button>
      </div>
    </details>
  );
};
