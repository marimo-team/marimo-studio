/**
 * Arrange the shell's surfaces, Notebook, Code, and Preview, as a tree of
 * panes and splits, and remember the arrangement in the browser.
 *
 * A preset remembers its divider positions independently of the custom
 * workspace. Compact windows show the last selected surface, leaving the
 * desktop arrangement intact. The workspace determines which surfaces are
 * available, including whether Studio has a link to the notebook editor.
 *
 * @module
 */
import { Schema } from "effect";

export const Surface = Schema.Literals(["notebook", "source", "preview"]);
export type Surface = typeof Surface.Type;
export const SURFACES: ReadonlyArray<Surface> = Surface.literals;
export const SURFACE_LABELS = {
  notebook: "Notebook",
  source: "Code",
  preview: "Preview",
} as const satisfies Record<Surface, string>;

/** Code and Preview require a selected view. Notebook requires an editor link. */
export const available = (
  workspace: { readonly editor: string | null },
  viewShown: boolean,
): ReadonlySet<Surface> =>
  new Set<Surface>(
    SURFACES.filter((surface) => (surface === "notebook" ? workspace.editor !== null : viewShown)),
  );

const SPLIT_MODES = ["notebook", "source", "editors", "all"] as const;
export const Mode = Schema.Literals([
  ...SPLIT_MODES,
  "notebook-only",
  "source-only",
  "preview",
  "workspace",
]);
export type Mode = typeof Mode.Type;
const SINGLE = {
  notebook: "notebook-only",
  source: "source-only",
  preview: "preview",
} as const satisfies Record<Surface, Mode>;

export type Axis = "x" | "y";
export type Placement = "left" | "right" | "above" | "below";

export const PLACEMENTS: ReadonlyArray<{
  readonly value: Placement;
  readonly label: string;
  readonly relation: string;
}> = [
  { value: "left", label: "Left", relation: "to the left of" },
  { value: "right", label: "Right", relation: "to the right of" },
  { value: "above", label: "Above", relation: "above" },
  { value: "below", label: "Below", relation: "below" },
];

export interface Pane {
  readonly type: "pane";
  readonly id: string;
  readonly surface: Surface;
}

export interface Split {
  readonly type: "split";
  readonly id: string;
  readonly axis: Axis;
  readonly ratio: number;
  readonly first: Node;
  readonly second: Node;
}

export type Node = Pane | Split;

export interface Layout {
  readonly mode: Mode;
  readonly source?: Node;
  readonly notebook?: Node;
  readonly editors?: Node;
  readonly all?: Node;
  /** The author's own arrangement. */
  readonly workspace?: Node;
  /** The surface a window too narrow for the panes shows. */
  readonly compact: Surface;
  readonly arranging: boolean;
}

export interface Rectangle {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
}

export interface Divider extends Rectangle {
  readonly id: string;
  readonly axis: Axis;
  readonly ratio: number;
  readonly bounds: Rectangle;
}

export interface Geometry {
  /** Whether the panes do not fit, so one surface shows at a time. */
  readonly compact: boolean;
  readonly size: Size;
  readonly panes: ReadonlyMap<Surface, Rectangle>;
  readonly dividers: ReadonlyArray<Divider>;
}

const DIVIDER_SIZE = 5;
const MINIMUM: Size = { width: 280, height: 220 };

const PLACEMENT_LAYOUT = {
  left: { axis: "x", addedFirst: true },
  right: { axis: "x", addedFirst: false },
  above: { axis: "y", addedFirst: true },
  below: { axis: "y", addedFirst: false },
} as const satisfies Record<Placement, { axis: Axis; addedFirst: boolean }>;

const pane = (surface: Surface): Pane => ({ type: "pane", id: `pane-${surface}`, surface });

const split = (id: string, axis: Axis, first: Node, second: Node, ratio = 0.5): Split => ({
  type: "split",
  id,
  axis,
  ratio,
  first,
  second,
});

const SPLITS = {
  notebook: split("notebook-preview", "x", pane("notebook"), pane("preview")),
  source: split("source-preview", "x", pane("source"), pane("preview")),
  editors: split("notebook-source", "x", pane("notebook"), pane("source")),
  all: split("all", "x", pane("notebook"), split("files", "y", pane("source"), pane("preview"))),
} as const;

const HOME = ["notebook", "preview", "source"] as const satisfies ReadonlyArray<Surface>;

const home = (available: ReadonlySet<Surface>) =>
  HOME.find((surface) => available.has(surface)) ?? "preview";

/** The layout a workspace that can show `available` opens with. */
export const initial = (available: ReadonlySet<Surface>): Layout => ({
  mode: available.has("notebook") ? "notebook" : "source",
  compact: home(available),
  arranging: false,
});

/** `node` with only the panes whose surface `keep` accepts, or null when none remain. */
const prune = (node: Node, keep: (surface: Surface) => boolean): Node | null => {
  if (node.type === "pane") {
    return keep(node.surface) ? node : null;
  }
  const first = prune(node.first, keep);
  const second = prune(node.second, keep);
  if (first === null) {
    return second;
  }
  if (second === null) {
    return first;
  }
  return { ...node, first, second };
};

const removeSurface = (node: Node, surface: Surface): Node | null =>
  prune(node, (current) => current !== surface);

const chosen = (layout: Layout): Node => {
  const { mode } = layout;
  switch (mode) {
    case "notebook-only":
      return pane("notebook");
    case "source-only":
      return pane("source");
    case "preview":
      return pane("preview");
    case "workspace":
      return layout.workspace ?? SPLITS.source;
    default:
      return layout[mode] ?? SPLITS[mode];
  }
};

/**
 * The tree the layout shows in a workspace that can show `available`: the
 * mode's tree without the panes of other surfaces, or the surface the
 * workspace opens with alone when none remain.
 */
export const tree = (layout: Layout, available: ReadonlySet<Surface>): Node =>
  prune(chosen(layout), (surface) => available.has(surface)) ?? pane(home(available));

export const visibleSurfaces = (node: Node): Array<Surface> =>
  node.type === "pane"
    ? [node.surface]
    : [...visibleSurfaces(node.first), ...visibleSurfaces(node.second)];

interface Size {
  readonly width: number;
  readonly height: number;
}

const minimumSize = (node: Node): Size => {
  if (node.type === "pane") {
    return MINIMUM;
  }
  const first = minimumSize(node.first);
  const second = minimumSize(node.second);
  return node.axis === "x"
    ? {
        width: first.width + second.width + DIVIDER_SIZE,
        height: Math.max(first.height, second.height),
      }
    : {
        width: Math.max(first.width, second.width),
        height: first.height + second.height + DIVIDER_SIZE,
      };
};

const constrainRatio = (node: Split, bounds: Rectangle): number => {
  const available = Math.max(1, (node.axis === "x" ? bounds.width : bounds.height) - DIVIDER_SIZE);
  const first = minimumSize(node.first);
  const second = minimumSize(node.second);
  const lower = Math.min(0.5, (node.axis === "x" ? first.width : first.height) / available);
  const upper = Math.max(0.5, 1 - (node.axis === "x" ? second.width : second.height) / available);
  return Math.min(upper, Math.max(lower, node.ratio));
};

const place = (node: Node, bounds: Rectangle) => {
  const panes = new Map<Surface, Rectangle>();
  const dividers: Array<Divider> = [];
  const visit = (current: Node, rectangle: Rectangle): void => {
    if (current.type === "pane") {
      panes.set(current.surface, rectangle);
      return;
    }
    const ratio = constrainRatio(current, rectangle);
    if (current.axis === "x") {
      const firstWidth = (rectangle.width - DIVIDER_SIZE) * ratio;
      const secondLeft = rectangle.left + firstWidth + DIVIDER_SIZE;
      visit(current.first, { ...rectangle, width: firstWidth });
      visit(current.second, {
        ...rectangle,
        left: secondLeft,
        width: rectangle.left + rectangle.width - secondLeft,
      });
      dividers.push({
        id: current.id,
        axis: "x",
        ratio,
        bounds: rectangle,
        left: rectangle.left + firstWidth,
        top: rectangle.top,
        width: DIVIDER_SIZE,
        height: rectangle.height,
      });
      return;
    }
    const firstHeight = (rectangle.height - DIVIDER_SIZE) * ratio;
    const secondTop = rectangle.top + firstHeight + DIVIDER_SIZE;
    visit(current.first, { ...rectangle, height: firstHeight });
    visit(current.second, {
      ...rectangle,
      top: secondTop,
      height: rectangle.top + rectangle.height - secondTop,
    });
    dividers.push({
      id: current.id,
      axis: "y",
      ratio,
      bounds: rectangle,
      left: rectangle.left,
      top: rectangle.top + firstHeight,
      width: rectangle.width,
      height: DIVIDER_SIZE,
    });
  };
  visit(node, bounds);
  return { panes, dividers };
};

export const fits = (node: Node, size: Size): boolean => {
  const minimum = minimumSize(node);
  return size.width >= minimum.width && size.height >= minimum.height;
};

/** A compact window can show any available surface while retaining the desktop layout. */
export const geometry = (node: Node, compact: Surface, width: number, height: number): Geometry => {
  const size = { width, height };
  if (width <= 0 || height <= 0) {
    return { compact: false, size, panes: new Map(), dividers: [] };
  }
  const bounds = { left: 0, top: 0, width, height };
  if (!fits(SPLITS.source, size) || !fits(node, size)) {
    return { compact: true, size, panes: new Map([[compact, bounds]]), dividers: [] };
  }
  return { compact: false, size, ...place(node, bounds) };
};

/**
 * `node` with split `id` at `ratio`, clamped to [0.1, 0.9]. A NaN ratio, from
 * a drag over a divider with no measured size, leaves the split as it is.
 */
export const updateRatio = (node: Node, id: string, ratio: number): Node => {
  if (node.type === "pane" || Number.isNaN(ratio)) {
    return node;
  }
  if (node.id === id) {
    return { ...node, ratio: Math.min(0.9, Math.max(0.1, ratio)) };
  }
  return {
    ...node,
    first: updateRatio(node.first, id, ratio),
    second: updateRatio(node.second, id, ratio),
  };
};

const equalized = (node: Node): Node =>
  node.type === "pane"
    ? node
    : { ...node, ratio: 0.5, first: equalized(node.first), second: equalized(node.second) };

const replacePane = (node: Node, surface: Surface, replacement: Node): Node => {
  if (node.type === "pane") {
    return node.surface === surface ? replacement : node;
  }
  return {
    ...node,
    first: replacePane(node.first, surface, replacement),
    second: replacePane(node.second, surface, replacement),
  };
};

const ids = (node: Node): Array<string> =>
  node.type === "pane" ? [node.id] : [node.id, ...ids(node.first), ...ids(node.second)];

const nextSplitId = (node: Node): string => {
  const taken = new Set(ids(node));
  let index = 1;
  while (taken.has(`custom-${index}`)) {
    index += 1;
  }
  return `custom-${index}`;
};

/** `node` with `added` placed beside `target`. */
export const splitSurface = (
  node: Node,
  target: Surface,
  added: Surface,
  placement: Placement,
): Node => {
  if (target === added || !visibleSurfaces(node).includes(target)) {
    return node;
  }
  const without = removeSurface(node, added) ?? node;
  const { axis, addedFirst } = PLACEMENT_LAYOUT[placement];
  const [first, second] = addedFirst ? [added, target] : [target, added];
  return replacePane(without, target, split(nextSplitId(without), axis, pane(first), pane(second)));
};

export const swapSurfaces = (node: Node, first: Surface, second: Surface): Node => {
  if (first === second) {
    return node;
  }
  const swap = (current: Node): Node => {
    if (current.type === "split") {
      return { ...current, first: swap(current.first), second: swap(current.second) };
    }
    if (current.surface === first) {
      return pane(second);
    }
    if (current.surface === second) {
      return pane(first);
    }
    return current;
  };
  return swap(node);
};

export const closeSurface = (node: Node, surface: Surface): Node =>
  removeSurface(node, surface) ?? node;

const withCompact = (layout: Layout, available: ReadonlySet<Surface>): Layout =>
  available.has(layout.compact) ? layout : { ...layout, compact: home(available) };

const matches = (node: Node, surfaces: ReadonlySet<Surface>) => {
  const visible = visibleSurfaces(node);
  return visible.length === surfaces.size && visible.every((surface) => surfaces.has(surface));
};

const modeFor = (surfaces: ReadonlySet<Surface>): Mode =>
  SPLIT_MODES.find((mode) => matches(SPLITS[mode], surfaces)) ??
  SINGLE[SURFACES.find((surface) => surfaces.has(surface)) ?? "preview"];

export const restore = (saved: Layout | undefined, available: ReadonlySet<Surface>): Layout => {
  if (saved === undefined) {
    return initial(available);
  }
  const panes = visibleSurfaces(chosen(saved));
  if (saved.mode !== "workspace" && panes.some((surface) => !available.has(surface))) {
    const remaining = panes.filter((surface) => available.has(surface));
    const mode = remaining.length ? modeFor(new Set(remaining)) : initial(available).mode;
    return withCompact({ ...saved, mode }, available);
  }
  return withCompact(saved, available);
};

export const selectMode = (layout: Layout, available: ReadonlySet<Surface>, mode: Mode): Layout => {
  const next = { ...layout, mode, arranging: false };
  const visible = visibleSurfaces(tree(next, available));
  return { ...next, compact: visible[0] ?? home(available) };
};

export const toggle = (
  layout: Layout,
  available: ReadonlySet<Surface>,
  surface: Surface,
): Layout => {
  if (!available.has(surface)) {
    return layout;
  }
  const visible = new Set(visibleSurfaces(tree(layout, available)));
  const hiding = visible.delete(surface);
  if (!hiding) {
    visible.add(surface);
  }
  if (visible.size === 0) {
    return layout;
  }
  const mode =
    layout.workspace && matches(layout.workspace, visible) ? "workspace" : modeFor(visible);
  const next = selectMode(layout, available, mode);
  return hiding ? next : { ...next, compact: surface };
};

export const reveal = (
  layout: Layout,
  available: ReadonlySet<Surface>,
  surface: Surface,
): Layout => {
  const mode = visibleSurfaces(tree(layout, available)).includes(surface) ? layout.mode : surface;
  return withCompact({ ...layout, mode, compact: surface, arranging: false }, available);
};

export const arrange = (
  layout: Layout,
  available: ReadonlySet<Surface>,
  node: Node,
  compact?: Surface,
): Layout => {
  const visible = visibleSurfaces(node);
  const focus = compact ?? layout.compact;
  return withCompact(
    {
      ...layout,
      mode: "workspace",
      workspace: node,
      compact: visible.includes(focus) ? focus : (visible[0] ?? home(available)),
    },
    available,
  );
};

export const selectCompact = (
  layout: Layout,
  available: ReadonlySet<Surface>,
  surface: Surface,
): Layout => (available.has(surface) ? { ...layout, compact: surface } : layout);

export const resize = (layout: Layout, available: ReadonlySet<Surface>, node: Node): Layout => {
  switch (layout.mode) {
    case "source":
    case "notebook":
    case "editors":
    case "all":
      return { ...layout, [layout.mode]: node };
    default:
      return arrange(layout, available, node);
  }
};

export const swapSides = (node: Split): Split => ({
  ...node,
  first: node.second,
  second: node.first,
  ratio: Math.max(0.1, 1 - node.ratio),
});

export const transpose = (node: Node): Node =>
  node.type === "pane"
    ? node
    : {
        ...node,
        axis: node.axis === "x" ? "y" : "x",
        first: transpose(node.first),
        second: transpose(node.second),
      };

export type Action = "arrange" | "equalize" | "reset";

export const apply = (layout: Layout, available: ReadonlySet<Surface>, action: Action): Layout => {
  switch (action) {
    case "arrange":
      return { ...layout, arranging: !layout.arranging };
    case "equalize":
      return resize(layout, available, equalized(tree(layout, available)));
    case "reset":
      return initial(available);
  }
};

const NodeSchema: Schema.Codec<Node> = Schema.Union([
  Schema.Struct({ type: Schema.Literal("pane"), id: Schema.String, surface: Surface }),
  Schema.Struct({
    type: Schema.Literal("split"),
    id: Schema.String.check(Schema.isMinLength(1)),
    axis: Schema.Literals(["x", "y"]),
    ratio: Schema.Number.check(Schema.isBetween({ minimum: 0.1, maximum: 0.9 })),
    first: Schema.suspend(() => NodeSchema),
    second: Schema.suspend(() => NodeSchema),
  }),
]);

const unique = (node: Node): boolean => {
  const surfaces = visibleSurfaces(node);
  const all = ids(node);
  return (
    new Set(all).size === all.length &&
    new Set(surfaces).size === surfaces.length &&
    (node.type === "split" || node.id === `pane-${node.surface}`) &&
    (node.type === "pane" || (unique(node.first) && unique(node.second)))
  );
};

const Tree = NodeSchema.check(Schema.makeFilter(unique));

const Stored = Schema.fromJsonString(
  Schema.Struct({
    schema: Schema.Literal(1),
    mode: Mode,
    source: Schema.optionalKey(Tree),
    notebook: Schema.optionalKey(Tree),
    editors: Schema.optionalKey(Tree),
    all: Schema.optionalKey(Tree),
    workspace: Schema.optionalKey(Tree),
    compact: Surface,
  }),
);

const decodeStored = Schema.decodeUnknownOption(Stored);
const encodeStored = Schema.encodeSync(Stored);

/** The layout saved in `storage` under `key`, or undefined when none can be read. */
export const load = (storage: Pick<Storage, "getItem">, key: string): Layout | undefined => {
  const saved = decodeStored(storage.getItem(key));
  if (saved._tag === "None") {
    return undefined;
  }
  const { schema: _, ...layout } = saved.value;
  return { ...layout, arranging: false };
};

/** Save `layout` in `storage` under `key`. */
export const save = (storage: Pick<Storage, "setItem">, key: string, layout: Layout): void => {
  const { arranging: _, ...saved } = layout;
  storage.setItem(key, encodeStored({ schema: 1, ...saved }));
};
