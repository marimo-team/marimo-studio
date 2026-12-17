import { it } from "@effect/vitest";
import { Arbitrary, Equal, Schema } from "effect";
import { describe, expect, test } from "vite-plus/test";

import * as Layout from "../src/Layout.ts";

const editor = "http://127.0.0.1:2718/?access_token=t";
const views = Layout.available({ editor: null }, true);
const authoring = Layout.available({ editor }, true);
const firstView = Layout.available({ editor }, false);
const source = Layout.initial(views);

const memory = () => {
  const items = new Map<string, string>();
  return {
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, value),
  };
};

describe("geometry", () => {
  test("lays Code and Preview side by side in a wide workspace", () => {
    const geometry = Layout.geometry(Layout.tree(source, views), source.compact, 1280, 760);
    expect(geometry.compact).toBe(false);
    expect([...geometry.panes.keys()]).toEqual(["source", "preview"]);
    expect(geometry.dividers).toHaveLength(1);
  });

  test("shows one surface at a time in a workspace too narrow for both", () => {
    const geometry = Layout.geometry(Layout.tree(source, views), "source", 390, 760);
    expect(geometry.compact).toBe(true);
    expect([...geometry.panes.entries()]).toEqual([
      ["source", { left: 0, top: 0, width: 390, height: 760 }],
    ]);
  });
});

describe("availability", () => {
  test("a workspace with an editor opens with Notebook beside Preview", () => {
    const layout = Layout.restore(undefined, authoring);
    const geometry = Layout.geometry(Layout.tree(layout, authoring), layout.compact, 1280, 760);
    const notebook = geometry.panes.get("notebook");
    const preview = geometry.panes.get("preview");
    expect([...geometry.panes.keys()]).toEqual(["notebook", "preview"]);
    expect(notebook).toMatchObject({ left: 0, top: 0, height: 760 });
    expect(preview).toMatchObject({ top: 0, height: 760, width: notebook?.width });
    expect(layout.compact).toBe("notebook");
  });

  test("a workspace without an editor opens with Code beside Preview", () => {
    const layout = Layout.restore(undefined, views);
    expect(Layout.visibleSurfaces(Layout.tree(layout, views))).toEqual(["source", "preview"]);
    expect(layout.compact).toBe("preview");
  });

  test("a layout saved with the Notebook opens without it in a workspace without an editor", () => {
    const saved = Layout.selectMode(Layout.initial(authoring), authoring, "all");
    const shown = Layout.restore(saved, views);
    expect(Layout.visibleSurfaces(Layout.tree(saved, authoring))).toEqual([
      "notebook",
      "source",
      "preview",
    ]);
    expect(Layout.visibleSurfaces(Layout.tree(shown, views))).toEqual(["source", "preview"]);
  });

  test("a notebook without views shows its editor alone, whatever layout was saved", () => {
    const saved = source;
    for (const layout of [Layout.restore(undefined, firstView), Layout.restore(saved, firstView)]) {
      expect(Layout.visibleSurfaces(Layout.tree(layout, firstView))).toEqual(["notebook"]);
      expect(layout.compact).toBe("notebook");
    }
  });
});

describe("commands", () => {
  test("toggling panes keeps at least one visible and restores custom positions", () => {
    const stacked = Layout.arrange(
      source,
      authoring,
      Layout.transpose(Layout.tree(source, authoring)),
    );
    const all = Layout.toggle(stacked, authoring, "notebook");
    expect(Layout.visibleSurfaces(Layout.tree(all, authoring))).toEqual([
      "notebook",
      "source",
      "preview",
    ]);
    const restored = Layout.toggle(all, authoring, "notebook");
    expect(Layout.tree(restored, authoring)).toEqual(Layout.tree(stacked, authoring));
    const preview = Layout.toggle(restored, authoring, "source");
    expect(Layout.visibleSurfaces(Layout.tree(preview, authoring))).toEqual(["preview"]);
    expect(Layout.toggle(preview, authoring, "preview")).toEqual(preview);
  });

  test("choosing a different pane on a phone leaves the desktop split intact", () => {
    const layout = Layout.selectCompact(Layout.initial(authoring), authoring, "source");
    const node = Layout.tree(layout, authoring);
    expect([...Layout.geometry(node, layout.compact, 390, 760).panes.keys()]).toEqual(["source"]);
    expect([...Layout.geometry(node, layout.compact, 1280, 760).panes.keys()]).toEqual([
      "notebook",
      "preview",
    ]);
  });

  test("each split remembers its own width across layout switches and reloads", () => {
    const storage = memory();
    let layout = Layout.initial(authoring);
    for (const [mode, ratio] of [
      ["source", 0.35],
      ["notebook", 0.6],
      ["editors", 0.45],
      ["all", 0.7],
    ] as const) {
      layout = Layout.selectMode(layout, authoring, mode);
      const node = Layout.tree(layout, authoring);
      layout = Layout.resize(layout, authoring, Layout.updateRatio(node, node.id, ratio));
    }
    Layout.save(storage, "layout", Layout.selectMode(layout, authoring, "preview"));
    const restored = Layout.restore(Layout.load(storage, "layout"), authoring);
    const width = (mode: Layout.Mode, surface: Layout.Surface) => {
      const next = Layout.selectMode(restored, authoring, mode);
      return Layout.geometry(Layout.tree(next, authoring), next.compact, 1005, 720).panes.get(
        surface,
      )?.width;
    };
    expect(width("source", "source")).toBe(350);
    expect(width("notebook", "notebook")).toBe(600);
    expect(width("editors", "notebook")).toBe(450);
    expect(width("all", "notebook")).toBe(700);
  });

  test("revealing Code alongside Preview keeps the preview visible", () => {
    const preview = Layout.toggle(source, views, "source");
    const revealed = Layout.reveal(preview, views, "source");
    expect(revealed.mode).toBe("source");
    expect(revealed.compact).toBe("source");
  });

  test("a resized divider keeps its ratio within bounds", () => {
    const tree = Layout.tree(source, views);
    const resized = Layout.resize(source, views, Layout.updateRatio(tree, "source-preview", 0.97));
    expect(Layout.tree(resized, views)).toMatchObject({ ratio: 0.9 });
  });
});

describe("storage", () => {
  test("restores the layout it saved", () => {
    const storage = memory();
    const arranged = Layout.arrange(
      source,
      views,
      Layout.splitSurface(Layout.tree(source, views), "preview", "source", "above"),
    );
    Layout.save(storage, "layout", arranged);
    expect(Layout.load(storage, "layout")).toEqual({ ...arranged, arranging: false });
  });

  test("reads a layout saved before the Notebook surface", () => {
    const storage = memory();
    const pane = (surface: string) => ({ type: "pane", id: `pane-${surface}`, surface });
    const sourceSplit = {
      type: "split",
      id: "source-preview",
      axis: "x",
      ratio: 0.4,
      first: pane("source"),
      second: pane("preview"),
    };
    storage.setItem(
      "layout",
      JSON.stringify({
        schema: 1,
        mode: "workspace",
        source: sourceSplit,
        workspace: { ...sourceSplit, axis: "y" },
        compact: "source",
      }),
    );
    expect(Layout.load(storage, "layout")).toEqual({
      mode: "workspace",
      source: sourceSplit,
      workspace: { ...sourceSplit, axis: "y" },
      compact: "source",
      arranging: false,
    });
  });

  test("starts over from a saved layout it cannot read", () => {
    const storage = memory();
    storage.setItem("layout", JSON.stringify({ schema: 1, mode: "workspace", source: {} }));
    expect(Layout.load(storage, "layout")).toBeUndefined();
    expect(Layout.restore(Layout.load(storage, "layout"), views)).toEqual(Layout.initial(views));
  });
});

/** What the author does to the layout, as the shell's controls call it. */
const Command = Schema.Union([
  Schema.TaggedStruct("SelectMode", { mode: Layout.Mode }),
  Schema.TaggedStruct("Toggle", { surface: Layout.Surface }),
  Schema.TaggedStruct("Reveal", { surface: Layout.Surface }),
  Schema.TaggedStruct("Split", {
    target: Layout.Surface,
    added: Layout.Surface,
    placement: Schema.Literals(["left", "right", "above", "below"]),
  }),
  Schema.TaggedStruct("Swap", { first: Layout.Surface, second: Layout.Surface }),
  Schema.TaggedStruct("Close", { surface: Layout.Surface }),
  Schema.TaggedStruct("SelectCompact", { surface: Layout.Surface }),
  Schema.TaggedStruct("Apply", {
    action: Schema.Literals(["arrange", "equalize", "reset"]),
  }),
  // A drag divides the pointer's offset by the split's measured size, which
  // is 0 for a split that has not been laid out.
  Schema.TaggedStruct("Drag", {
    divider: Schema.Int.check(Schema.isBetween({ minimum: 0, maximum: 3 })),
    offset: Schema.Literals([-400, 0, 120, 640, 2000]),
    size: Schema.Literals([0, 480, 1280]),
  }),
]);
type Command = typeof Command.Type;

const splits = (node: Layout.Node): Array<Layout.Split> =>
  node.type === "pane" ? [] : [node, ...splits(node.first), ...splits(node.second)];

const step = (
  layout: Layout.Layout,
  available: ReadonlySet<Layout.Surface>,
  command: Command,
): Layout.Layout => {
  const current = Layout.tree(layout, available);
  switch (command._tag) {
    case "SelectMode":
      return Layout.selectMode(layout, available, command.mode);
    case "Toggle":
      return Layout.toggle(layout, available, command.surface);
    case "Reveal":
      return Layout.reveal(layout, available, command.surface);
    case "Split":
      return Layout.arrange(
        layout,
        available,
        Layout.splitSurface(current, command.target, command.added, command.placement),
        command.added,
      );
    case "Swap":
      return Layout.arrange(
        layout,
        available,
        Layout.swapSurfaces(current, command.first, command.second),
      );
    case "Close":
      return Layout.arrange(layout, available, Layout.closeSurface(current, command.surface));
    case "SelectCompact":
      return Layout.selectCompact(layout, available, command.surface);
    case "Apply":
      return Layout.apply(layout, available, command.action);
    case "Drag": {
      const dividers = splits(current);
      const divider = dividers[command.divider % Math.max(1, dividers.length)];
      if (divider === undefined) {
        return layout;
      }
      const ratio = command.offset / command.size;
      return Layout.resize(layout, available, Layout.updateRatio(current, divider.id, ratio));
    }
  }
};

/** Every layout the author passes through, from the one `available` opens with. */
const layouts = (available: ReadonlySet<Layout.Surface>, commands: ReadonlyArray<Command>) => {
  let layout = Layout.restore(undefined, available);
  const passed = [layout];
  for (const command of commands) {
    layout = step(layout, available, command);
    passed.push(layout);
  }
  return passed;
};

/**
 * A workspace's surfaces: any of them, holding Preview or Notebook, since the
 * shell shows panes for a view or for marimo's editor.
 */
const Surfaces = Arbitrary.map(
  Arbitrary.schema(Schema.Array(Layout.Surface)),
  (drawn): ReadonlySet<Layout.Surface> =>
    new Set(drawn.includes("notebook") ? drawn : [...drawn, "preview"]),
);

const Commands = Arbitrary.array(Arbitrary.schema(Command), { maxLength: 12 });

/** Whether `layout` gives rectangles only to surfaces in `available`, wide or narrow. */
const showsOnly = (layout: Layout.Layout, available: ReadonlySet<Layout.Surface>) => {
  const node = Layout.tree(layout, available);
  return (
    available.has(layout.compact) &&
    [1280, 390].every((width) =>
      [...Layout.geometry(node, layout.compact, width, 760).panes.keys()].every((surface) =>
        available.has(surface),
      ),
    )
  );
};

const ratios = (layout: Layout.Layout) =>
  [layout.source, layout.workspace, layout.notebook, layout.editors, layout.all].flatMap((node) =>
    node ? splits(node).map((split) => split.ratio) : [],
  );

describe("layout model", () => {
  it.prop(
    "shows only the surfaces the workspace can show, now and when reopened",
    { available: Surfaces, reopened: Surfaces, commands: Commands },
    ({ available, reopened, commands }) => {
      const storage = memory();
      return layouts(available, commands).every((layout) => {
        Layout.save(storage, "layout", layout);
        const next = Layout.restore(Layout.load(storage, "layout"), reopened);
        return showsOnly(layout, available) && showsOnly(next, reopened);
      });
    },
    { arbitrary: { runs: 300 } },
  );

  it.prop(
    "every split keeps a ratio in [0.1, 0.9] and survives a save and load",
    { available: Surfaces, commands: Commands },
    ({ available, commands }) => {
      const storage = memory();
      return layouts(available, commands).every((layout) => {
        Layout.save(storage, "layout", layout);
        return (
          ratios(layout).every((ratio) => ratio >= 0.1 && ratio <= 0.9) &&
          Equal.equals(Layout.load(storage, "layout"), { ...layout, arranging: false })
        );
      });
    },
    { arbitrary: { runs: 300 } },
  );
});
