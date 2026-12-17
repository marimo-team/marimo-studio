/**
 * Flechette, and the data source a decoded table carries. Loaded on the first
 * Arrow value, so a page that reads only JSON never fetches it.
 *
 * A table carries its codec, fingerprint, and Arrow IPC bytes under
 * `Symbol.for("marimo-studio.data-source")`, which the starters'
 * `getMarimoDataSource()` reads.
 *
 * @module
 */
import type { Table } from "@uwdata/flechette";

export { tableFromIPC } from "@uwdata/flechette";

export const DATA_SOURCE: unique symbol = Symbol.for("marimo-studio.data-source");

export interface DataSource {
  readonly codec: "arrow-ipc-v1";
  /** Equal for tables read from the same value. */
  readonly fingerprint: string;
  readonly bytes: Uint8Array<ArrayBuffer>;
}

export type MarimoArrowTable = Table & { readonly [DATA_SOURCE]: DataSource };

/** Attach `source` to `table` as a non-enumerable, read-only property. */
export const attach = (table: Table, source: DataSource): MarimoArrowTable => {
  Object.defineProperty(table, DATA_SOURCE, { value: source });
  // SAFETY: the property defined above is the one `MarimoArrowTable` adds.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  return table as MarimoArrowTable;
};
