/**
 * The `marimo-studio` module a view page imports.
 *
 * ```js
 * import { connect } from "marimo-studio";
 *
 * const notebook = await connect();
 * notebook.subscribe((snapshot) => console.log(snapshot.cells));
 * await notebook.run(["summary"]);
 * await notebook.set({ threshold: 5 });
 * const { value } = await notebook.value("metrics.total");
 * const stop = notebook.follow("metrics.total", (state) => console.log(state.status, state.value));
 * ```
 *
 * `connect()` shares the page's connection with its hosts and resolves once
 * the notebook's state arrives. On a page that reads several notebooks, a
 * name takes its source in front, as in `lab:metrics.total`.
 * Every value it hands out is plain data. Failures reject with a
 * `StudioError`, and an aborted call rejects with its signal's reason.
 *
 * @module
 */
import { sources } from "./composition.ts";
import { open } from "./page.ts";

/** Output as the notebook rendered it. */
export interface Media {
  readonly mimetype: string;
  /** Text, or base64 for binary media types. */
  readonly data: string;
}

/** Where a cell's latest execution is, or `idle` when it has none. */
export type CellStatus =
  | "idle"
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "skipped";

/** Whether a result still reflects its cell's code and the values that cell read. */
export type Freshness =
  | { readonly kind: "current" }
  | { readonly kind: "outdated"; readonly reason: "replaced" | "updated" | "edited" };

/** One named cell's latest result. */
export interface CellResult {
  /** The name an element shows the cell by, such as `summary` or `lab:summary`. */
  readonly name: string;
  readonly id: string;
  /**
   * Whether the page shows this cell's results. False for a cell that no
   * `<marimo-cell>` element names and `cells` in `view.toml` does not list. Its
   * `output` is then null and its error's `message` empty, whatever it produced.
   */
  readonly shown: boolean;
  readonly status: CellStatus;
  /** The output the latest execution set, or null when it set none. */
  readonly output: Media | null;
  /** Null while the cell runs or when it has no result. */
  readonly freshness: Freshness | null;
  /** The error the cell raised. */
  readonly error: { readonly name: string | null; readonly message: string } | null;
}

/**
 * A reconnecting or failed stream keeps its last cells. A failed stream has
 * stopped. An added notebook is `connecting` until its first state arrives.
 */
export type ConnectionStatus = "connecting" | "live" | "reconnecting" | "failed";

/** A runtime's status, or null for a notebook that has none. */
export type RuntimeStatus = "starting" | "ready" | "stopping" | "ended" | null;

/** The page's named cells at one moment, and its notebook's runtime. */
export interface NotebookSnapshot {
  /** The connection behind `cells`: with several notebooks, the least live one. */
  readonly connection: ConnectionStatus;
  readonly runtime: RuntimeStatus;
  readonly cells: ReadonlyArray<CellResult>;
}

/** What the page knows of one notebook it reads. */
export interface NotebookSource {
  readonly id: string;
  readonly name: string;
  /** The operations this view may call, such as `runtime.run`. */
  readonly operations: ReadonlyArray<string>;
  readonly connection: ConnectionStatus;
  readonly runtime: RuntimeStatus;
}

export interface RequestOptions {
  readonly signal?: AbortSignal | undefined;
}

/** A value read as `json-v1`. */
export type JsonValue =
  | null
  | boolean
  | number
  | string
  | ReadonlyArray<JsonValue>
  | { readonly [key: string]: JsonValue };

/** One cell of a `MarimoTable`. */
export type MarimoCell = string | number | bigint | boolean | object | null;

/** One row of a `MarimoTable`, by column name. */
export interface MarimoRow {
  // The notebook decides its tables' columns.
  // oxlint-disable-next-line quality/no-unsafe-dictionary-type
  readonly [column: string]: MarimoCell;
}

/** One column of a `MarimoTable`. */
export interface MarimoColumn<Cell = MarimoCell> extends Iterable<Cell | null> {
  readonly length: number;
  readonly nullCount: number;
  at(index: number): Cell | null;
  toArray(): ArrayLike<Cell | null> & Iterable<Cell | null>;
}

/** The key a `MarimoTable` keeps its `DataSource` under. */
export const DATA_SOURCE: unique symbol = Symbol.for("marimo-studio.data-source");

/** The Arrow IPC bytes a table was decoded from, which its readers share. */
export interface DataSource {
  readonly codec: "arrow-ipc-v1";
  /** Equal for tables read from the same value. */
  readonly fingerprint: string;
  readonly bytes: Uint8Array<ArrayBuffer>;
}

/**
 * A value read as `arrow-ipc-v1`: an immutable Flechette `Table`, whose rows
 * have the fields of `Row`.
 */
export interface MarimoTable<Row extends object = MarimoRow> extends Iterable<Row> {
  /** The bytes of a table a read delivered. A table `select()` makes has none. */
  readonly [DATA_SOURCE]?: DataSource;
  readonly numRows: number;
  readonly numCols: number;
  readonly names: ReadonlyArray<keyof Row & string>;
  readonly schema: {
    readonly fields: ReadonlyArray<{
      readonly name: string;
      readonly type: { readonly typeId: number };
      readonly nullable: boolean;
    }>;
  };
  get(index: number): Row;
  getChild<Name extends keyof Row & string>(name: Name): MarimoColumn<Row[Name]> | undefined;
  select<Name extends keyof Row & string>(names: ReadonlyArray<Name>): MarimoTable<Pick<Row, Name>>;
  toColumns(): { readonly [Name in keyof Row]: ArrayLike<Row[Name]> & Iterable<Row[Name]> };
  toArray(): Array<Row>;
}

/** A decoded value, as a `mo-value` element's `marimoValue` holds it. */
export type MarimoValue = JsonValue | MarimoTable;

/** A value and the revision of the variable it was read at. */
export interface NotebookValue<Value> {
  readonly value: Value;
  readonly revision: { readonly executionId: string; readonly update: number };
}

export interface ValueOptions extends RequestOptions {
  /**
   * `json-v1`, or `arrow-ipc-v1` for a table. Without one, `value()` reads
   * `json-v1`, and `follow()` a table as Arrow and any other value as JSON.
   */
  readonly codec?: "json-v1" | "arrow-ipc-v1" | undefined;
}

/**
 * A followed value, as an element that shows it reports itself in
 * `data-state`. `updating` keeps the previous value while a new one is on
 * its way. `connecting` comes before the notebook's first state.
 */
export type ValueState<Value = MarimoValue> =
  | {
      readonly status: "ready" | "updating";
      readonly value: Value;
      /** The revision of the variable `value` was read at. */
      readonly revision: { readonly executionId: string; readonly update: number };
      /** Whether `value` is outdated, or null while the cell that bound it still runs. */
      readonly freshness: Freshness | null;
      readonly error?: undefined;
    }
  | {
      readonly status: "connecting" | "loading" | "missing";
      readonly value?: undefined;
      readonly revision?: undefined;
      readonly freshness?: undefined;
      readonly error?: undefined;
    }
  | {
      readonly status: "error";
      readonly error: StudioError;
      readonly value?: undefined;
      readonly revision?: undefined;
      readonly freshness?: undefined;
    };

/**
 * The page's notebook, and any others its view adds by name. `id`, `name`,
 * `operations`, and the snapshot's `runtime` describe the page's own notebook.
 */
export interface Notebook {
  readonly id: string;
  readonly name: string;
  /** The operations this view may call, such as `runtime.run`. */
  readonly operations: ReadonlyArray<string>;
  /**
   * One notebook of the page by the name `view.toml` gives it, as it is now.
   * Throws a `StudioError` for a name the view does not declare.
   */
  source(name: string): NotebookSource;
  snapshot(): NotebookSnapshot;
  /** Call `listener` with each new snapshot. Returns the unsubscribe function. */
  subscribe(listener: (snapshot: NotebookSnapshot) => void): () => void;
  /** The latest result of the cell named `name`. */
  cell(name: string): CellResult | undefined;
  /**
   * Run the named cells. Resolves once the host accepted the run. Requires the
   * view's `run` capability, and rejects with code `forbidden` otherwise.
   */
  run(names: ReadonlyArray<string>, options?: RequestOptions): Promise<void>;
  /**
   * Set controls to new values, by the variable that holds each, such as
   * `{ total: 5, "lab:rate": 0.2 }`, once their cells have bound them. A value
   * is what the control reports for that choice: a number for a slider, a list
   * for a multiselect, and an option's label, or null for none, for a dropdown.
   * Resolves once the host accepted the values. The cells that read them run
   * next, and `follow()` reports their results. Requires the view's
   * `controls` capability, and rejects with code `forbidden` otherwise. A
   * control the page does not show rejects with
   * `projection-target-not-allowed`, and a value it does not take with
   * `invalid-request`.
   */
  set(
    controls: { readonly [variable: string]: JsonValue },
    options?: RequestOptions,
  ): Promise<void>;
  /**
   * Read the current value `name` names, once its cell has bound it: a value
   * the view's `view.toml` declares, such as `order-counts`, or a selector
   * such as `metrics.total`. Requires the view's `values` capability and a
   * name the view declares. Rejects with the code a `mo-value` element
   * reports, such as `projection-target-not-allowed` or `value-missing`.
   */
  value(name: string, options?: ValueOptions): Promise<NotebookValue<MarimoValue>>;
  /**
   * Call `listener` with the state of the value `name` names, soon after this
   * returns and then whenever it changes. Takes the names `value()` takes,
   * and reports a failure as the `error` state. The value is never older than
   * one the listener already received. Returns the function that stops it,
   * as aborting `options.signal` and `close()` do.
   */
  follow<Value = MarimoValue>(
    name: string,
    listener: (state: ValueState<Value>) => void,
    options?: ValueOptions,
  ): () => void;
  /** Stop following the notebook. The page's elements keep their connection. */
  close(): void;
}

/** A failure of the page API. `code` is stable, such as `forbidden` or `unknown-cell`. */
// Page code catches this from promises, outside any Effect failure channel.
// @effect-diagnostics-next-line extendsNativeError:off
export class StudioError extends Error {
  override readonly name = "StudioError";
  readonly code: string;
  readonly hint: string | undefined;

  constructor(code: string, message: string, hint?: string) {
    super(message);
    this.code = code;
    this.hint = hint;
  }
}

/**
 * Connect to the page's notebook. Resolves once its state arrives, or, on a
 * page where every notebook has a name, the first one's. The others join later.
 */
export function connect(options: RequestOptions = {}): Promise<Notebook> {
  return open(
    sources,
    options,
    (problem) => new StudioError(problem.code, problem.message, problem.hint),
  );
}

/** A place in a view's source, such as `main.typ:12:3`. */
export interface SourceLocation {
  readonly path: string;
  readonly line: number;
  readonly column: number;
}

/** A problem a render reported. `hint` is empty when there is no advice. */
export interface RenderDiagnostic {
  readonly code: string;
  readonly severity: "warning" | "error";
  readonly message: string;
  readonly hint: string;
  readonly source: SourceLocation | null;
}

/**
 * A part of a rendered file and the notebook results it shows: a rectangle in
 * fractions of the surface from its top left, on `page` of a PDF, an image,
 * or a video's frames from `start` until `end` seconds.
 */
export interface RenderRegion {
  readonly file: string;
  readonly rect: {
    readonly x: number;
    readonly y: number;
    readonly width: number;
    readonly height: number;
  };
  readonly reads: ReadonlyArray<string>;
  readonly page: number | null;
  readonly start: number | null;
  readonly end: number | null;
  readonly source: SourceLocation | null;
  readonly label: string | null;
}

/** One rendered file, with the URL the page fetches it from. */
export interface RenderFileRecord {
  readonly path: string;
  readonly mediaType: string;
  readonly size: number;
  readonly url: string;
}

/**
 * The files a `<marimo-output render>` element shows, as `element.marimoRender`
 * and its `marimo-output-ready` and `marimo-output-updated` events carry
 * them. `bundle` is the files' content identity, `main` and `preview` name
 * files in `files`, `absent` lists the targets the render read without a
 * current result, and `regions` locates the parts that notebook results
 * produced.
 */
export interface RenderRecord {
  readonly render: string;
  readonly bundle: string;
  readonly main: string;
  readonly preview: string | null;
  readonly files: ReadonlyArray<RenderFileRecord>;
  readonly warnings: ReadonlyArray<RenderDiagnostic>;
  readonly absent: ReadonlyArray<string>;
  readonly regions: ReadonlyArray<RenderRegion>;
}

/** The detail of a render element's `marimo-output-error` event. */
export interface RenderErrorDetail {
  readonly render: string;
  readonly code: string;
  readonly message: string;
  readonly hint: string;
  readonly diagnostics: ReadonlyArray<RenderDiagnostic>;
}
