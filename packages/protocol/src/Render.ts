/**
 * The files Studio renders from notebook results for a view's page.
 *
 * A view whose provider renders, such as the Typst or LaTeX provider, names
 * each render by the project file it starts from, such as `main.typ`. The
 * gateway renders it whenever a result it reads changes and keeps the files
 * of the last render that succeeded. A view page follows each render's
 * `Render` record on its stream, `_studio/events` below the view's root,
 * where a `render` event carries the record as it now is:
 *
 * ```text
 * event: render
 * data: {"render":{"source":"main.typ","state":{"status":"ready"},"bundle":{…}}}
 * ```
 *
 * The record keeps `bundle` while a new render runs and after one fails, so
 * a page shows the last files beside the render's state. Each file's `url`
 * names its bytes by content and resolves against the view's root.
 *
 * @module
 */

import * as S from "@marimo-team/host-protocol/Schemas";
import { Schema } from "effect";

import { Diagnostic, SourceLocation } from "./Diagnostic.ts";
import { changed } from "./internal/events.ts";
import { Integer } from "./internal/schema.ts";

const Text = Schema.String.check(Schema.isMinCodePoints(1));

const relative = (path: string) =>
  path
    .split("/")
    .every(
      (segment) => segment !== "" && segment !== "." && segment !== ".." && !/\\/.test(segment),
    );

const RelativePath = Schema.String.check(
  Schema.makeFilter(relative, { expected: "a relative path" }),
);

export const RenderSource = RelativePath.annotate({
  description:
    "The project file a render starts from, such as `main.typ`, as a\npath below the view's directory with `/` between segments.\n",
  identifier: "RenderSource",
});

export const BundleId = Schema.String.check(Schema.isPattern(/^[a-f0-9]{64}$/))
  .annotate({
    description:
      "Identifies a bundle by its content: the SHA-256 of its files, their\nmedia types, its main and preview files, and its regions.\n",
  })
  .pipe(Schema.brand("BundleId"))
  .annotate({ identifier: "BundleId" });

const BundlePath = RelativePath.annotate({
  description: "A file's path inside its bundle, with `/` between segments.",
});

export const RenderFile = Schema.Struct({
  path: BundlePath,
  media_type: Text.annotateKey({
    description: "The file's media type, such as `application/pdf`.",
  }),
  size: Integer.check(Schema.isGreaterThanOrEqualTo(0)).annotateKey({
    description: "The file's length in bytes.",
  }),
  url: Text.annotateKey({
    description:
      "Where the page fetches the file, relative to the view's root. It\nnames the file by content, so its bytes never change, and it\nanswers byte ranges.\n",
  }),
}).annotate({ description: "One file of a bundle.", identifier: "RenderFile" });

const Fraction = Schema.Number.check(Schema.isBetween({ minimum: 0, maximum: 1 }));
const Extent = Fraction.check(Schema.isGreaterThan(0));
// Region arithmetic in floating point may overshoot an edge by rounding.
const EDGE = 1e-6;

export const Rect = Schema.Struct({
  x: Fraction,
  y: Fraction,
  width: Extent,
  height: Extent,
})
  .check(
    Schema.makeFilter(
      (rect) => rect.x + rect.width <= 1 + EDGE && rect.y + rect.height <= 1 + EDGE,
      {
        expected: "a rectangle inside its surface",
      },
    ),
  )
  .annotate({
    description:
      "A rectangle in fractions of its surface's width and height,\nmeasured from the top left corner.\n",
    identifier: "Rect",
  });

export const RenderRegion = Schema.Struct({
  file: BundlePath.annotateKey({ description: "The bundle file the part belongs to." }),
  rect: Rect,
  reads: Schema.Array(Text.check(Schema.isMaxLength(4096)))
    .check(Schema.isMinLength(1), Schema.isMaxLength(64))
    .annotateKey({
      description:
        "The results the part shows. Each is a target the render reads,\noptionally narrowed by `.field` and `[index]` steps, such as\n`rows[3].total`.\n",
    }),
  page: Schema.NullOr(Integer.check(Schema.isGreaterThanOrEqualTo(1))).annotateKey({
    description: "The PDF page, counted from 1. Null for an image or a video.",
  }),
  start: Schema.NullOr(Schema.Number.check(Schema.isGreaterThanOrEqualTo(0))).annotateKey({
    description: "The second of a video the part first shows at. Null for the start.",
  }),
  end: Schema.NullOr(Schema.Number.check(Schema.isGreaterThan(0))).annotateKey({
    description: "The second of a video the part stops showing at. Null for the end.",
  }),
  source: Schema.NullOr(SourceLocation).annotateKey({
    description: "Where the render's source places the part.",
  }),
  label: Schema.NullOr(Text.check(Schema.isMaxLength(256))).annotateKey({
    description: "A readable name for the part. Null names it by its first read.",
  }),
})
  .check(
    Schema.makeFilter(({ start, end }) => start === null || end === null || end > start, {
      expected: "a region that ends after it starts",
    }),
  )
  .annotate({
    description:
      "A part of a rendered file and the notebook results it shows: a\nrectangle on one PDF page, on an image, or on a video's frames\nfrom `start` until `end`.\n",
    identifier: "RenderRegion",
  });

export const RenderRead = Schema.Struct({
  kind: Schema.Literals(["value", "output", "cell"]).annotateKey({
    description:
      "`value` reads a value as JSON, `output` places a value as media,\nand `cell` places a named cell's output.\n",
  }),
  target: Text.annotateKey({
    description: "The value selector or the cell name the render reads, such as `summary.rooms`.",
  }),
  cell_id: Schema.NullOr(S.CellId).annotateKey({
    description: "The cell that produced the result the render read. Null without one.",
  }),
  cell_name: Schema.NullOr(Schema.String).annotateKey({
    description: "That cell's name, `_` for an anonymous cell. Null without a cell.",
  }),
}).annotate({
  description: "One target a render reads, and the cell whose result it read.",
  identifier: "RenderRead",
});

type Content = {
  readonly main: string;
  readonly preview: string | null;
  readonly files: ReadonlyArray<{ readonly path: string }>;
  readonly regions: ReadonlyArray<{ readonly file: string }>;
};

const consistent = (bundle: Content) => {
  const paths = new Set(bundle.files.map((file) => file.path));
  return (
    paths.size === bundle.files.length &&
    paths.has(bundle.main) &&
    (bundle.preview === null || (bundle.preview !== bundle.main && paths.has(bundle.preview))) &&
    bundle.regions.every((region) => paths.has(region.file))
  );
};

export const RenderBundle = Schema.Struct({
  id: BundleId,
  main: BundlePath.annotateKey({ description: "The file a reader opens and downloads." }),
  preview: Schema.NullOr(BundlePath).annotateKey({
    description:
      "A companion a page shows in the main file's place, such as a\nvideo's poster image. Null without one.\n",
  }),
  files: Schema.Array(RenderFile).check(Schema.isMinLength(1), Schema.isMaxLength(1024)),
  regions: Schema.Array(RenderRegion)
    .check(Schema.isMaxLength(4096))
    .annotateKey({ description: "The parts of the files that notebook results produced." }),
  warnings: Schema.Array(Diagnostic).annotateKey({
    description: "What the render reported about these results without failing.",
  }),
  absent: Schema.Array(Text).annotateKey({
    description:
      "The targets the render read without a current result, which it\nrendered with the source's default.\n",
  }),
  reads: Schema.Array(RenderRead).annotateKey({
    description: "Every target the render read, in the order the source declares them.",
  }),
})
  .check(
    Schema.makeFilter(consistent, {
      expected:
        "a bundle that lists each file once, and whose main file, preview, and regions name its files",
    }),
  )
  .annotate({
    description:
      "The files one render published for one set of notebook results,\nand what it read to produce them.\n",
    identifier: "RenderBundle",
  });

export const RenderRendering = Schema.Struct({ status: Schema.Literal("rendering") }).annotate({
  identifier: "RenderRendering",
});

export const RenderReady = Schema.Struct({ status: Schema.Literal("ready") }).annotate({
  identifier: "RenderReady",
});

export const RenderFailed = Schema.Struct({
  status: Schema.Literal("failed"),
  diagnostics: Schema.Array(Diagnostic)
    .check(Schema.isMinLength(1))
    .annotateKey({ description: "Why the render has no files for the current results." }),
}).annotate({ identifier: "RenderFailed" });

export const RenderState = Schema.Union([RenderRendering, RenderReady, RenderFailed]).annotate({
  description:
    "Where a render is, tagged on `status`. A `rendering` render waits\nfor the notebook's results or runs the provider. A `ready` render's\n`bundle` holds the files of the current results. A `failed` render\ncould not render them, and `bundle` keeps the last files it did.\n",
  identifier: "RenderState",
});

export const Render = Schema.Struct({
  source: RenderSource,
  state: RenderState,
  bundle: Schema.NullOr(RenderBundle).annotateKey({
    description: "The files of the last render that succeeded. Null until one has.",
  }),
}).annotate({
  description: "One render of a view, as it now is.",
  identifier: "Render",
});
export type Render = typeof Render.Type;

/** The `render` event of a view page's stream. */
export const RenderEvent = changed("render", "Render", Render);

export type RenderFile = typeof RenderFile.Type;
export type RenderRegion = typeof RenderRegion.Type;
export type RenderRead = typeof RenderRead.Type;
export type RenderBundle = typeof RenderBundle.Type;

/**
 * The renders made with a page's recordings, `index.json` in
 * `_studio/renders/` below its root. `sources` names the notebooks a render
 * reads, with null for the one its view sits beside. An entry's `states` name
 * one recorded state of each, in the same order, and `record` the position of
 * their record in `records`.
 */
export const RecordedRenders = Schema.Struct({
  schema: Schema.Literal(1),
  renders: Schema.Array(
    Schema.Struct({
      source: RenderSource,
      sources: Schema.Array(Schema.NullOr(Schema.String)),
      entries: Schema.Array(
        Schema.Struct({ states: Schema.Array(Schema.String), record: Integer }),
      ),
    }),
  ),
  records: Schema.Array(Render),
});
export type RecordedRenders = typeof RecordedRenders.Type;

/** The index's path below the page's root. */
export const RECORDED_RENDERS = "_studio/renders/index.json";
