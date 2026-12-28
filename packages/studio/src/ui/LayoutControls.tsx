import {
  ArrowLeftRightIcon,
  ArrowUpDownIcon,
  CheckIcon,
  CodeXmlIcon,
  Columns2Icon,
  EyeIcon,
  NotebookIcon,
  Rows2Icon,
} from "lucide-react";

import * as Layout from "../Layout.ts";

const icons = { notebook: NotebookIcon, source: CodeXmlIcon, preview: EyeIcon };

interface Props {
  layout: Layout.Layout;
  available: ReadonlySet<Layout.Surface>;
  geometry: Layout.Geometry;
  /** Whether Results covers the panes, so the toolbar shows none of them. */
  covered: boolean;
  onLayout: (layout: Layout.Layout) => void;
}

/** The layout after the author chose `surface` in the toolbar. */
const choose = (
  { layout, available, geometry, covered }: Props,
  surface: Layout.Surface,
): Layout.Layout => {
  if (geometry.compact) {
    return Layout.selectCompact(layout, available, surface);
  }
  return covered
    ? Layout.reveal(layout, available, surface)
    : Layout.toggle(layout, available, surface);
};

const ArrangementTools = ({ layout, available, geometry, onLayout }: Props) => {
  const tree = Layout.tree(layout, available);
  if (tree.type !== "split") {
    return null;
  }
  const columns = tree.axis === "x";
  const Swap = columns ? ArrowLeftRightIcon : ArrowUpDownIcon;
  const Rotate = columns ? Rows2Icon : Columns2Icon;
  const rotated = Layout.transpose(tree);
  const change = (node: Layout.Node) => onLayout(Layout.arrange(layout, available, node));
  return (
    <div className="studio-layout-group" role="group" aria-label="Arrange split">
      <button
        type="button"
        className="studio-control studio-layout-button"
        onClick={() => change(Layout.swapSides(tree))}
      >
        <Swap className="studio-mode-icon" aria-hidden />
        {columns ? "Swap sides" : "Swap rows"}
      </button>
      {Layout.fits(rotated, geometry.size) ? (
        <button
          type="button"
          className="studio-control studio-layout-button"
          onClick={() => change(rotated)}
        >
          <Rotate className="studio-mode-icon" aria-hidden />
          {columns ? "Stack vertically" : "Side by side"}
        </button>
      ) : null}
    </div>
  );
};

export const LayoutControls = (props: Props) => {
  const { layout, available, geometry, covered, onLayout } = props;
  const { panes, compact } = geometry;
  if (layout.arranging && !compact) {
    return (
      <div className="studio-controls">
        <ArrangementTools {...props} />
        <button
          type="button"
          className="studio-control studio-layout-button"
          aria-label="Done arranging"
          onClick={() => onLayout(Layout.apply(layout, available, "arrange"))}
        >
          <CheckIcon className="studio-mode-icon" aria-hidden />
          Done
        </button>
      </div>
    );
  }
  return (
    <div className="studio-controls" role="group" aria-label="Visible panes">
      {Layout.SURFACES.filter((surface) => available.has(surface)).map((surface) => {
        const active = !covered && panes.has(surface);
        const Icon = icons[surface];
        return (
          <button
            key={surface}
            type="button"
            className="studio-control studio-layout-button"
            aria-pressed={active}
            aria-label={Layout.SURFACE_LABELS[surface]}
            title={Layout.SURFACE_LABELS[surface]}
            disabled={active && panes.size === 1}
            onClick={() => onLayout(choose(props, surface))}
          >
            <Icon className="studio-mode-icon" aria-hidden />
            <span>{Layout.SURFACE_LABELS[surface]}</span>
          </button>
        );
      })}
    </div>
  );
};
