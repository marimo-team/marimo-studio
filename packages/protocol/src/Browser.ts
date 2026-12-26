/**
 * The configuration a `browser` host runs a view's notebook from.
 *
 * A view whose notebook sets `runtime = "browser"` runs that notebook in the
 * reader's browser, in [Pyodide](https://pyodide.org/), the CPython
 * interpreter compiled to WebAssembly. The entry document names its
 * `Configuration` in `Entry.SOURCES`. The page starts a worker that loads
 * Pyodide from `pyodide`, installs the marimo wheel at `wheel`, and runs the
 * notebook source in `notebook`. The page's Studio API is answered inside
 * the page under `grant`.
 *
 * ```text
 * index.html                                     the view's entry document
 * _marimo-studio/browser/configuration.json      the Configuration
 * _marimo-studio/assets/wheels/marimo-….whl      the marimo wheel the worker installs
 * ```
 *
 * @module
 */

import { Schema } from "effect";
import { HttpApi, OpenApi } from "effect/http-api";

import { hostTransform } from "./internal/openapi.ts";
import { ViewName, ViewRevision } from "./View.ts";

/** The version of the configuration format this module describes. */
export const VERSION = 1;

/**
 * The most bytes an encoded configuration may hold. Export refuses a larger
 * one with `browser-configuration-too-large`.
 */
export const MAX_BYTES = 16 * 1024 * 1024;

export const Source = Schema.Struct({
  language: Schema.String.annotateKey({
    description: "The language the source runs in, such as `python`.",
  }),
  source: Schema.String.annotateKey({ description: "The source text." }),
  filename: Schema.String.annotateKey({
    description: "The file the source came from, relative to the view, as problems name it.",
  }),
}).annotate({
  description: "Source a read runs where the value lives: a transform, or rules.",
  identifier: "BrowserSource",
});

export const Transform = Schema.Struct({
  ...Source.fields,
  call: Schema.NullOr(Schema.String).annotateKey({
    description:
      "The function of the source the read applies to the value, or null\nfor a source that is one expression evaluating to a callable.\n",
  }),
}).annotate({
  description: "The transform a declared value applies to the selected value.",
  identifier: "BrowserTransform",
});

export const Value = Schema.Struct({
  variable: Schema.String.annotateKey({ description: "The variable the value reads." }),
  pointer: Schema.String.annotateKey({
    description: "An RFC 6901 JSON Pointer into the variable. Empty selects the whole value.",
  }),
  transform: Schema.NullOr(Transform).annotateKey({
    description: "The transform applied after the pointer, or null.",
  }),
  accept: Schema.Array(Schema.String).annotateKey({
    description:
      "The media types the value reads in, in order of preference. Empty\nasks for the runtime's own rendering.\n",
  }),
  fixed_accept: Schema.Boolean.annotateKey({
    description:
      "Whether `accept` limits the types a request may ask for. A request\nfor none of them answers `not-acceptable`.\n",
  }),
}).annotate({
  description: "One value the page may read by name.",
  identifier: "BrowserValue",
});

export const Grant = Schema.Struct({
  operations: Schema.Array(Schema.String).annotateKey({
    description:
      "The operations the view's capabilities grant. A record's\n`operations` list keeps those the in-browser host serves.\n",
  }),
  values: Schema.Record(Schema.String, Value).annotateKey({
    description:
      "The values the page may read, by name: those `view.toml` declares\nand those the page's elements show.\n",
  }),
  rules: Schema.Array(Source).annotateKey({
    description:
      "The modules of rules every read applies ahead of the default rules,\nin order. Each defines `register(rules)`.\n",
  }),
  any_value: Schema.Boolean.annotateKey({
    description:
      "Whether the page may also read any selector it names, for elements\nwhose selectors are chosen at run time.\n",
  }),
}).annotate({
  description: "What the view's page may do with its notebook.",
  identifier: "BrowserGrant",
});

export const NotebookSource = Schema.Struct({
  filename: Schema.String.check(Schema.isMinCodePoints(1)).annotateKey({
    description: "The notebook's file name, which marimo reports as the notebook's name.",
  }),
  source: Schema.String.annotateKey({
    description:
      "The notebook's source. Its PEP 723 `dependencies` name the\npackages the worker installs before it runs the cells.\n",
  }),
}).annotate({ identifier: "BrowserNotebook" });

export const Configuration = Schema.Struct({
  version: Schema.Literal(VERSION).annotateKey({
    description: "The configuration format. A reader refuses a version it does not know.",
  }),
  view: ViewName,
  revision: ViewRevision.annotateKey({
    description: "The build of the view whose page runs the notebook.",
  }),
  pyodide: Schema.String.annotateKey({
    description:
      "The URL of the Pyodide distribution the worker loads, ending in\n`/`. It holds `pyodide.mjs` and the packages of its lockfile.\n",
  }),
  wheel: Schema.String.annotateKey({
    description: "The URL of the marimo wheel the worker installs, relative to this file.",
  }),
  notebook: NotebookSource,
  grant: Grant,
}).annotate({
  description:
    "Everything a `browser` host needs to run a view's notebook in the\npage, in `configuration.json`.\n",
  identifier: "BrowserConfiguration",
});
export type Configuration = typeof Configuration.Type;

/** A document of the configuration's schemas, from which Studio generates its Python models. */
export const Api = HttpApi.make("Browser")
  .annotate(HttpApi.AdditionalSchemas, [Configuration])
  .annotate(OpenApi.Transform, hostTransform)
  .annotate(OpenApi.Title, "marimo Studio browser host configuration")
  .annotate(OpenApi.Version, `${VERSION}.0.0`)
  .annotate(
    OpenApi.Description,
    "The configuration an exported or served view's `browser` host runs\nits notebook from. It defines no routes.\n",
  );
