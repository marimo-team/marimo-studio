/// <reference path="../page-api.d.ts" />
/// <reference path="../marimo-studio.d.ts" />
// @deno-types="npm:@types/react@19.2.10"
import { useEffect, useState } from "react";

import { useNotebookValue } from "../lib/use-notebook-value.ts";
import { connect } from "marimo-studio";

import { type EventSummary, formatMagnitude } from "../operations-data.ts";

interface Magnitudes {
  catalog_minimum_magnitude: number;
  maximum_magnitude: number;
  magnitude_step: number;
}

/** Values for the notebook's controls, by the variables that hold them. */
interface Filter {
  readonly minimum_magnitude: number;
  readonly review_status: string;
}

const notebook = connect();

/** Set the notebook's filter, and show the choice until its results arrive. */
export const EventFilter = (
  { summary }: { summary: EventSummary | undefined },
) => {
  const { value: magnitudes } = useNotebookValue<Magnitudes>(
    "seismic_parameters",
  );
  const { value: statuses } = useNotebookValue<Record<string, string>>(
    "review_status.options",
  );
  const [choice, setChoice] = useState<Filter | null>(null);

  // One request carries a whole drag.
  useEffect(() => {
    if (choice === null) return;
    const timer = setTimeout(() => {
      notebook.then((page) => page.set({ ...choice })).catch(() =>
        setChoice(null)
      );
    }, 120);
    return () => clearTimeout(timer);
  }, [choice]);

  useEffect(() => {
    setChoice((held) =>
      held?.minimum_magnitude === summary?.minimum_magnitude &&
        held?.review_status === summary?.status
        ? null
        : held
    );
  }, [summary]);

  const ready = summary !== undefined && magnitudes !== undefined &&
    statuses !== undefined;
  const filter = choice ?? {
    minimum_magnitude: summary?.minimum_magnitude ?? 0,
    review_status: summary?.status ?? "",
  };

  return (
    <div className="event-filter">
      <span hidden mo-value="seismic_parameters" />
      <span hidden mo-value="review_status.options" />
      <label>
        <span>Minimum magnitude</span>
        <input
          type="range"
          disabled={!ready}
          min={magnitudes?.catalog_minimum_magnitude}
          max={magnitudes?.maximum_magnitude}
          step={magnitudes?.magnitude_step}
          value={filter.minimum_magnitude}
          onChange={(event) =>
            setChoice({
              ...filter,
              // A step of 0.1 leaves a remainder that no recorded state has.
              minimum_magnitude: Number(event.target.valueAsNumber.toFixed(1)),
            })}
        />
        <output>{ready ? formatMagnitude(filter.minimum_magnitude) : "…"}</output>
      </label>
      <label>
        <span>Review status</span>
        <select
          disabled={!ready}
          value={filter.review_status}
          onChange={(event) =>
            setChoice({ ...filter, review_status: event.target.value })}
        >
          {Object.keys(statuses ?? {}).map((status) => (
            <option key={status}>{status}</option>
          ))}
        </select>
      </label>
    </div>
  );
};
