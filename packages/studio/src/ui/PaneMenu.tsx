import { useRef } from "react";

import * as Layout from "../Layout.ts";
import { MenuChevron } from "./icons.tsx";
import { useDisclosureMenu } from "./useDisclosureMenu.ts";

/** The arrangement a pane action produces, and the surface a narrow window then shows. */
export interface Arrangement {
  readonly tree: Layout.Node;
  readonly compact?: Layout.Surface | undefined;
}

export const PaneMenu = ({
  target,
  tree,
  available,
  onApply,
}: {
  target: Layout.Surface;
  tree: Layout.Node;
  available: ReadonlySet<Layout.Surface>;
  onApply: (arrangement: Arrangement) => void;
}) => {
  const details = useRef<HTMLDetailsElement>(null);
  const menu = useDisclosureMenu({ detailsRef: details });
  const visible = Layout.visibleSurfaces(tree);
  const missing = Layout.SURFACES.filter(
    (surface) => available.has(surface) && !visible.includes(surface),
  );
  const peers = visible.filter((surface) => surface !== target);
  const label = Layout.SURFACE_LABELS;
  const apply = (arrangement: Arrangement) => {
    onApply(arrangement);
    details.current?.removeAttribute("open");
  };
  const placements = (
    describe: (placement: (typeof Layout.PLACEMENTS)[number]) => string,
    arrangement: (placement: Layout.Placement) => Arrangement,
  ) => (
    <div className="studio-placement-grid">
      {Layout.PLACEMENTS.map((placement) => (
        <button
          key={placement.value}
          type="button"
          className="studio-menu-item studio-placement-action"
          data-placement={placement.value}
          aria-label={describe(placement)}
          onClick={() => apply(arrangement(placement.value))}
        >
          <span
            className="studio-placement-icon"
            data-placement={placement.value}
            aria-hidden="true"
          />
          <span>{placement.label}</span>
        </button>
      ))}
    </div>
  );

  return (
    <details
      ref={menu.detailsRef}
      className="studio-menu studio-pane-menu"
      data-studio-disclosure-menu
      onKeyDown={menu.onKeyDown}
      onToggle={menu.onToggle}
    >
      <summary
        ref={menu.triggerRef}
        className="studio-control studio-menu-trigger studio-pane-menu-trigger"
        aria-label={`Arrange ${label[target]} pane`}
      >
        <span className="studio-pane-menu-label">Arrange</span>
        <MenuChevron />
      </summary>
      <div className="studio-menu-popover studio-pane-popover">
        {missing.map((surface, index) => (
          <div key={surface} className="studio-pane-action-section">
            {index > 0 ? <div className="studio-menu-separator" /> : null}
            <strong className="studio-menu-heading">Add {label[surface]}</strong>
            {placements(
              (placement) => `Add ${label[surface]} ${placement.relation} ${label[target]}`,
              (placement) => ({
                tree: Layout.splitSurface(tree, target, surface, placement),
                compact: surface,
              }),
            )}
          </div>
        ))}
        {peers.map((surface) => (
          <div key={surface} className="studio-pane-action-section">
            <strong className="studio-menu-heading">
              Move {label[target]} beside {label[surface]}
            </strong>
            {placements(
              (placement) => `Move ${label[target]} ${placement.relation} ${label[surface]}`,
              (placement) => ({
                tree: Layout.splitSurface(tree, surface, target, placement),
                compact: target,
              }),
            )}
          </div>
        ))}
        {peers.length > 0 ? (
          <>
            {missing.length > 0 ? <div className="studio-menu-separator" /> : null}
            <strong className="studio-menu-heading">Arrange</strong>
            {peers.map((surface) => (
              <button
                key={surface}
                type="button"
                className="studio-menu-item"
                onClick={() => apply({ tree: Layout.swapSurfaces(tree, target, surface) })}
              >
                Swap with {label[surface]}
              </button>
            ))}
            <div className="studio-menu-separator" />
            <button
              type="button"
              className="studio-menu-item"
              onClick={() => apply({ tree: Layout.closeSurface(tree, target) })}
            >
              Close pane
            </button>
          </>
        ) : null}
      </div>
    </details>
  );
};
