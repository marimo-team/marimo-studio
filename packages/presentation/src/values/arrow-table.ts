/**
 * Flechette, and the data source a decoded table carries. Loaded on the first
 * Arrow value, so a page that reads only JSON never fetches it.
 *
 * @module
 */
import type { Table } from "@uwdata/flechette";

import type { DataSource, MarimoTable } from "../api.ts";

export { tableFromIPC } from "@uwdata/flechette";

/** Attach `source` to `table` as the non-enumerable, read-only `DATA_SOURCE` property. */
export const attach = (table: Table, source: DataSource): MarimoTable => {
  Object.defineProperty(table, Symbol.for("marimo-studio.data-source"), { value: source });
  // SAFETY: Flechette's table has every member `MarimoTable` names, and the
  // property defined above is its data source.
  // oxlint-disable-next-line typescript/no-unsafe-type-assertion
  return table as Table & MarimoTable;
};
