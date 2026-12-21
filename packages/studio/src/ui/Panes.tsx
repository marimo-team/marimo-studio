import type { ReactNode } from "react";

import { useCallback, useLayoutEffect, useMemo, useState } from "react";

import type { Arrangement } from "./PaneMenu.tsx";

import * as Layout from "../Layout.ts";
import { Divider } from "./Divider.tsx";
import { PaneMenu } from "./PaneMenu.tsx";

const paneStyle = (rectangle: Layout.Rectangle | undefined) =>
  rectangle === undefined
    ? undefined
    : {
        left: rectangle.left,
        top: rectangle.top,
        width: rectangle.width,
        height: rectangle.height,
      };

const Pane = ({
  arranging,
  available,
  children,
  rectangle,
  surface,
  tree,
  onArrange,
}: {
  arranging: boolean;
  available: ReadonlySet<Layout.Surface>;
  children: ReactNode;
  rectangle: Layout.Rectangle | undefined;
  surface: Layout.Surface;
  tree: Layout.Node;
  onArrange: (arrangement: Arrangement) => void;
}) => {
  const hidden = rectangle === undefined;
  const label = Layout.SURFACE_LABELS[surface];
  return (
    <section
      className="studio-pane"
      data-surface={surface}
      aria-label={label}
      hidden={hidden}
      inert={hidden}
      style={paneStyle(rectangle)}
    >
      <div className="studio-arrange-chrome" hidden={!arranging}>
        <strong>{label}</strong>
        <PaneMenu target={surface} tree={tree} available={available} onApply={onArrange} />
      </div>
      {children}
      {arranging ? (
        <span className="studio-visually-hidden">Pane arrangement is active</span>
      ) : null}
    </section>
  );
};

/** The measured geometry of the workspace element for `tree`. */
export const useGeometry = (tree: Layout.Node, compact: Layout.Surface) => {
  const [element, setElement] = useState<HTMLElement | null>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    if (!element) {
      return;
    }
    const measure = () => {
      const { width, height } = element.getBoundingClientRect();
      // A hidden dock reports zero size. Keep its split so the focused pane
      // is available as soon as the dock reopens.
      if (width === 0 && height === 0) {
        return;
      }
      setSize((current) =>
        current.width === width && current.height === height ? current : { width, height },
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  const geometry = useMemo(
    () => Layout.geometry(tree, compact, size.width, size.height),
    [tree, compact, size.width, size.height],
  );
  return { element, ref: setElement, geometry };
};

/**
 * A pane for each available surface, laid out by the author's layout, with
 * dividers that resize the splits. A pane stays mounted while the layout
 * hides it, so its frames keep their pages. A divider being dragged previews
 * its tree until it is released.
 */
export const Panes = ({
  layout,
  available,
  dragging,
  workspace,
  geometry,
  contents,
  onLayout,
  onDrag,
}: {
  layout: Layout.Layout;
  available: ReadonlySet<Layout.Surface>;
  dragging: Layout.Node | null;
  workspace: {
    readonly element: HTMLElement | null;
    readonly ref: (element: HTMLElement | null) => void;
  };
  geometry: Layout.Geometry;
  /** What each available surface's pane holds. */
  contents: Readonly<Record<Layout.Surface, ReactNode>>;
  onLayout: (layout: Layout.Layout) => void;
  onDrag: (tree: Layout.Node | null) => void;
}) => {
  const tree = dragging ?? Layout.tree(layout, available);
  const [resizing, setResizing] = useState<Layout.Axis | null>(null);
  const arrange = useCallback(
    (arrangement: Arrangement) =>
      onLayout(Layout.arrange(layout, available, arrangement.tree, arrangement.compact)),
    [layout, available, onLayout],
  );
  const commit = useCallback(
    (next: Layout.Node) => {
      onDrag(null);
      onLayout(Layout.resize(layout, available, next));
    },
    [layout, available, onDrag, onLayout],
  );
  const cancel = useCallback(() => onDrag(null), [onDrag]);
  const arranging = layout.arranging && !geometry.compact;
  return (
    <main
      ref={workspace.ref}
      className="studio-workspace"
      aria-label="Studio workspace"
      data-compact={geometry.compact}
      data-arranging={arranging}
      data-resizing={resizing ?? undefined}
    >
      <div className="studio-surface-layer">
        {Layout.SURFACES.filter((surface) => available.has(surface)).map((surface) => (
          <Pane
            key={surface}
            surface={surface}
            rectangle={geometry.panes.get(surface)}
            tree={tree}
            available={available}
            arranging={arranging}
            onArrange={arrange}
          >
            {contents[surface]}
          </Pane>
        ))}
      </div>
      <div className="studio-divider-layer">
        {geometry.dividers.map((divider) => (
          <Divider
            key={divider.id}
            divider={divider}
            tree={tree}
            workspace={workspace.element}
            onPreview={onDrag}
            onCommit={commit}
            onCancel={cancel}
            onResize={setResizing}
          />
        ))}
      </div>
      <div
        className="studio-resize-scrim"
        data-axis={resizing ?? undefined}
        hidden={resizing === null}
      />
    </main>
  );
};
