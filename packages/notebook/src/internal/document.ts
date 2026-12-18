/**
 * Assemble complete document revisions from cell and document events.
 *
 * @module
 */
import type { NotebookEvent } from "@marimo-studio/protocol/Client";
import type * as S from "@marimo-team/host-protocol/Schemas";

/** The cell records and revision belong to the same complete host update. */
interface Confirmed {
  readonly revision: typeof S.Document.Type;
  readonly cells: ReadonlyMap<string, typeof S.Cell.Type>;
}

export interface Assembly {
  readonly current: Confirmed | null;
  readonly pending: {
    readonly revision: typeof S.Document.Type | null;
    readonly cells: ReadonlyMap<string, typeof S.Cell.Type>;
  } | null;
}

export const initial: Assembly = { current: null, pending: null };

/**
 * Snapshots and compacted replays publish their final document at `ready`.
 * Each live update publishes when its ordering document arrives.
 */
export function reduce(
  state: Assembly,
  event: NotebookEvent,
  phase: "snapshot" | "replay" | "live",
): Assembly {
  const pending = () =>
    state.pending ?? {
      revision: state.current?.revision ?? null,
      cells: state.current?.cells ?? new Map(),
    };
  if ("_tag" in event) {
    return state;
  }
  switch (event.event) {
    case "cell":
      return {
        ...state,
        pending: {
          ...pending(),
          cells: new Map(pending().cells).set(event.data.cell.id, event.data.cell),
        },
      };
    case "cell.removed": {
      const cells = new Map(pending().cells);
      cells.delete(event.data.id);
      return { ...state, pending: { ...pending(), cells } };
    }
    case "document": {
      const next = { revision: event.data.document, cells: pending().cells };
      return phase === "live" ? publish(next) : { ...state, pending: next };
    }
    case "ready":
      if (state.pending === null) {
        return state;
      }
      if (phase === "live") {
        throw new Error("Stream ended with an incomplete document update");
      }
      return state.pending.revision === null
        ? initial
        : publish({ ...state.pending, revision: state.pending.revision });
    default:
      return state;
  }
}

function publish(document: Confirmed): Assembly {
  const { revision, cells } = document;
  const ids = new Set(revision.order);
  if (
    ids.size !== revision.order.length ||
    ids.size !== cells.size ||
    [...ids].some((id) => !cells.has(id)) ||
    [...cells.values()].some(
      (cell) => cell.notebook_id !== revision.notebook_id || cell.version > revision.version,
    )
  ) {
    throw new Error("Document records do not match its revision");
  }
  return { current: document, pending: null };
}
