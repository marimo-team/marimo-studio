/**
 * Reduce notebook events into the state a page shows, and select a cell's
 * results from it.
 *
 * `reduce` folds the events of one notebook stream into `Records`, and `view`
 * turns those into `State`. Both are pure. Record events replace the record
 * with the same id, `<kind>.removed` deletes it, `execution.removed` also
 * drops the execution's items, and `reset` starts over.
 *
 * A host may keep a cell's completed execution until the next one completes, so
 * two executions of a cell can be present, in any order. `latestExecution`,
 * `result`, and `displayed` choose between them.
 *
 * @module
 */
import type { NotebookEvent } from "@marimo-studio/protocol/Client";
import type { Schemas as Experimental } from "@marimo-team/host-protocol/experimental";
import type * as S from "@marimo-team/host-protocol/Schemas";

import { Schema } from "effect";

import * as Assembly from "./internal/document.ts";

type Cell = typeof S.Cell.Type;
type Analysis = typeof Experimental.Analysis.Type;
type Execution = typeof S.Execution.Type;
type Output = typeof S.Output.Type;
type Console = typeof S.Console.Type;
type Variable = typeof S.Variable.Type;

/** A complete document revision with its cells in display order. */
export type Document = typeof S.Document.Type & {
  readonly cells: ReadonlyArray<Cell>;
};

/** The notebook as its stream describes it. */
export interface State {
  /** Metadata and the operations this client may call, or null after removal. */
  readonly notebook: typeof S.Notebook.Type | null;
  /** The latest complete document, or null before the first one. */
  readonly document: Document | null;
  /** Analysis for the current document revision, when the host provides it. */
  readonly analysis: Analysis | null;
  /** The runtime, or null when the notebook has none. */
  readonly runtime: typeof S.Runtime.Type | null;
  readonly runs: Readonly<Record<string, typeof S.Run.Type>>;
  readonly executions: Readonly<Record<string, Execution>>;
  readonly outputs: Readonly<Record<string, Output>>;
  readonly consoles: Readonly<Record<string, Console>>;
  readonly variables: Readonly<Record<string, Variable>>;
  readonly inputs: Readonly<Record<string, typeof S.Input.Type>>;
}

/** A cell at the version a client read, for a run that requires that version. */
export interface CellVersion {
  readonly id: typeof S.CellId.Type;
  readonly etag: (typeof S.Cell.Type)["etag"];
}

/** What a stream has delivered so far, before it becomes `State`. */
export interface Records extends Omit<State, "document"> {
  /** `snapshot` until the first `ready`, `replay` while a resumed stream catches up. */
  readonly phase: "snapshot" | "replay" | "live";
  readonly assembly: Assembly.Assembly;
}

export function initial(): Records {
  return {
    phase: "snapshot",
    assembly: Assembly.initial,
    notebook: null,
    analysis: null,
    runtime: null,
    runs: {},
    executions: {},
    outputs: {},
    consoles: {},
    variables: {},
    inputs: {},
  };
}

/** The records a resumed stream starts from: everything so far, replaying. */
export function resume(records: Records): Records {
  return { ...records, phase: "replay" };
}

function without<T>(records: Readonly<Record<string, T>>, id: string) {
  const next = { ...records };
  delete next[id];
  return next;
}

function withoutExecution<T extends { readonly execution_id: string }>(
  records: Readonly<Record<string, T>>,
  id: string,
): Record<string, T> {
  return Object.fromEntries(Object.entries(records).filter(([, item]) => item.execution_id !== id));
}

function withoutResult(records: Records, id: string): Records {
  return {
    ...records,
    executions: without(records.executions, id),
    consoles: withoutExecution(records.consoles, id),
    outputs: withoutExecution(records.outputs, id),
    variables: withoutExecution(records.variables, id),
    inputs: withoutExecution(records.inputs, id),
  };
}

const isRemoval = Schema.is(Schema.Struct({ id: Schema.String }));

function describes(analysis: Analysis, document: typeof S.Document.Type | undefined): boolean {
  return analysis.notebook_id === document?.notebook_id && analysis.document_etag === document.etag;
}

/** Apply one event. Throws when the stream breaks the document's invariants. */
export function reduce(records: Records, event: NotebookEvent): Records {
  if ("_tag" in event) {
    // The protocol of marimo 0.26.0 has `output.removed`, which that host sends
    // only to remove an execution: first its output, then each other item, and
    // the execution last. Dropping them together keeps a half-removed result
    // from standing as the cell's own.
    const owner =
      event.event === "output.removed" && isRemoval(event.data)
        ? records.outputs[event.data.id]?.execution_id
        : undefined;
    return owner === undefined ? records : withoutResult(records, owner);
  }
  if (event.event === "reset") {
    return initial();
  }
  if (event.event === "notebook.removed") {
    return records.notebook !== null && event.data.id !== records.notebook.id
      ? records
      : { ...initial(), phase: records.phase };
  }
  const assembly = Assembly.reduce(records.assembly, event, records.phase);
  if (assembly !== records.assembly) {
    records = { ...records, assembly };
  }
  switch (event.event) {
    case "ready":
      return { ...records, phase: "live" };
    case "notebook":
      return { ...records, notebook: event.data.notebook };
    case "document":
      return records.analysis !== null && !describes(records.analysis, event.data.document)
        ? { ...records, analysis: null }
        : records;
    case "analysis": {
      const { analysis } = event.data;
      const revision = assembly.pending?.revision ?? assembly.current?.revision;
      return analysis.notebook_id === records.notebook?.id && describes(analysis, revision)
        ? { ...records, analysis }
        : records;
    }
    case "runtime":
      return { ...records, runtime: event.data.runtime };
    case "runtime.removed":
      return {
        ...records,
        runtime: records.runtime?.id === event.data.id ? null : records.runtime,
      };
    case "run":
      return { ...records, runs: { ...records.runs, [event.data.run.id]: event.data.run } };
    case "run.removed":
      return { ...records, runs: without(records.runs, event.data.id) };
    case "execution":
      return {
        ...records,
        executions: { ...records.executions, [event.data.execution.id]: event.data.execution },
      };
    case "execution.removed":
      return withoutResult(records, event.data.id);
    case "console":
      return {
        ...records,
        consoles: { ...records.consoles, [event.data.console.id]: event.data.console },
      };
    case "console.removed":
      return { ...records, consoles: without(records.consoles, event.data.id) };
    case "output":
      return {
        ...records,
        outputs: { ...records.outputs, [event.data.output.id]: event.data.output },
      };
    case "variable":
      return {
        ...records,
        variables: { ...records.variables, [event.data.variable.id]: event.data.variable },
      };
    case "variable.removed":
      return { ...records, variables: without(records.variables, event.data.id) };
    case "input":
      return { ...records, inputs: { ...records.inputs, [event.data.input.id]: event.data.input } };
    default:
      return records;
  }
}

const documents = new WeakMap<Assembly.Assembly, Document | null>();

/** The state `records` describe. Equal assemblies share one `document`. */
export function view(records: Records): State {
  const { phase: _phase, assembly, analysis, ...rest } = records;
  let document = documents.get(assembly);
  if (document === undefined) {
    const confirmed = assembly.current;
    document =
      confirmed === null
        ? null
        : {
            ...confirmed.revision,
            cells: confirmed.revision.order.map((id) => {
              const cell = confirmed.cells.get(id);
              if (cell === undefined) {
                throw new Error("The document is incomplete.");
              }
              return cell;
            }),
          };
    documents.set(assembly, document);
  }
  return {
    ...rest,
    document,
    analysis:
      analysis !== null &&
      analysis.notebook_id === rest.notebook?.id &&
      describes(analysis, assembly.current?.revision)
        ? analysis
        : null,
  };
}

/** The cell named `name`. Anonymous cells, named `_`, have no name to select. */
export function cell(state: State, name: string): Cell | undefined {
  if (name === "_") {
    return undefined;
  }
  return state.document?.cells.find((candidate) => candidate.name === name);
}

/** A cell's executions that count, by what they are to the cell. */
interface CellExecutions {
  readonly latest: Execution;
  readonly result: Execution | undefined;
}

const executionsByCell = new WeakMap<State["executions"], Map<string, CellExecutions>>();
const outputsByExecution = new WeakMap<State["outputs"], Map<string, Output>>();

/** Whether the host skipped the attempt for another, so it is no result of its cell. */
function superseded({ state }: Execution): boolean {
  return (
    state.status === "completed" &&
    state.outcome.kind === "skipped" &&
    state.outcome.reason === "superseded"
  );
}

function executionsOf(state: State, cellId: string): CellExecutions | undefined {
  let byCell = executionsByCell.get(state.executions);
  if (byCell === undefined) {
    byCell = new Map<string, CellExecutions>();
    for (const execution of Object.values(state.executions)) {
      if (execution.cell_id === null || superseded(execution)) {
        continue;
      }
      const { latest, result } = byCell.get(execution.cell_id) ?? {};
      byCell.set(execution.cell_id, {
        latest: latest === undefined || later(execution, latest) ? execution : latest,
        result:
          execution.state.status === "completed" &&
          (result === undefined || later(execution, result))
            ? execution
            : result,
      });
    }
    executionsByCell.set(state.executions, byCell);
  }
  return byCell.get(cellId);
}

/**
 * The cell's latest execution: the one not yet completed when there is one,
 * otherwise the most recently created. An attempt skipped as `superseded`
 * never counts.
 */
export function latestExecution(state: State, cellId: string): Execution | undefined {
  return executionsOf(state, cellId)?.latest;
}

/**
 * The cell's latest completed execution, whose result stays the cell's while
 * the next execution is queued or running.
 */
export function result(state: State, cellId: string): Execution | undefined {
  return executionsOf(state, cellId)?.result;
}

/** Of two executions created at the same time, the one the stream named last is later. */
function later(execution: Execution, than: Execution): boolean {
  const pending = execution.state.status !== "completed";
  if (pending !== (than.state.status !== "completed")) {
    return pending;
  }
  return (execution.created_at ?? "") >= (than.created_at ?? "");
}

/**
 * The output the cell displays: its latest execution's, or the one of its
 * `result` while the latest runs and has set none.
 */
export function displayed(state: State, cellId: string): Output | undefined {
  const { latest, result } = executionsOf(state, cellId) ?? {};
  if (latest === undefined) {
    return undefined;
  }
  return (
    output(state, latest.id) ??
    (latest.state.status === "completed" || result === undefined
      ? undefined
      : output(state, result.id))
  );
}

/** The execution's output item, absent until its code first sets one. */
export function output(state: State, executionId: string): Output | undefined {
  let byExecution = outputsByExecution.get(state.outputs);
  if (byExecution === undefined) {
    byExecution = new Map<string, Output>();
    for (const item of Object.values(state.outputs)) {
      if (!byExecution.has(item.execution_id)) {
        byExecution.set(item.execution_id, item);
      }
    }
    outputsByExecution.set(state.outputs, byExecution);
  }
  return byExecution.get(executionId);
}

/** The execution's console entries in `seq` order. */
export function console(state: State, executionId: string): ReadonlyArray<Console> {
  return Object.values(state.consoles)
    .filter((item) => item.execution_id === executionId)
    .sort((a, b) => a.seq - b.seq);
}

/**
 * Whether the notebook has the results of a run. As its editor opens, marimo
 * renders the cells that hold markdown alone, before it runs the cell that
 * defines `mo`. So an execution counts once each parent of its cell has one in
 * the same runtime.
 */
export function hasRun(state: State): boolean {
  const cells = state.analysis?.cells ?? {};
  const executions = Object.values(state.executions);
  return executions.some(({ cell_id: id, runtime_id: runtime }) => {
    if (id === null) {
      return false;
    }
    const parents = (Object.hasOwn(cells, id) ? cells[id].parents : undefined) ?? [];
    return parents.every((parent) =>
      executions.some((other) => other.cell_id === parent && other.runtime_id === runtime),
    );
  });
}

/** The variable bound under `name`, preferring a cell that currently defines it. */
export function variable(state: State, name: string): Variable | undefined {
  let first: Variable | undefined;
  for (const item of Object.values(state.variables)) {
    if (item.name !== name) {
      continue;
    }
    if (state.analysis === null) {
      return item;
    }
    const cellId = state.executions[item.execution_id]?.cell_id;
    const { cells } = state.analysis;
    if (cellId && Object.hasOwn(cells, cellId) && cells[cellId].defs.includes(name)) {
      return item;
    }
    first ??= item;
  }
  return first;
}
