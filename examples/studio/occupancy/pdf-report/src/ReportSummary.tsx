import { dayLabel, fixed, grouped, percent } from "./report/format.ts";
import type { OccupancyAnalysis } from "./report/types.ts";

export const ReportSummary = ({ report }: { report: OccupancyAnalysis }) => {
  const { summary, model, sensor_profiles } = report;
  const evidence = model.evidence.find((row) => Math.abs(row.threshold - model.default_threshold) < 1e-6);

  return (
    <article className="report-summary">
      <section data-marimo-lens-inputs="report-summary">
        <h2>Room use</h2>
        <p>{dayLabel(summary.period_start)} to {dayLabel(summary.period_end)} · {grouped(summary.observations)} readings</p>
        <dl className="room-metrics">
          <div><dt>Occupied share</dt><dd>{percent(summary.occupancy_rate)}</dd></div>
          <div><dt>Occupied time</dt><dd>{fixed(summary.estimated_occupied_hours, 1)} h</dd></div>
        </dl>
      </section>
      <section data-marimo-lens-inputs="report-sensors">
        <h2>Sensor conditions</h2>
        <table>
          <caption>Mean readings by room state</caption>
          <thead><tr><th scope="col">Sensor</th><th scope="col">Vacant</th><th scope="col">Occupied</th></tr></thead>
          <tbody>
            {sensor_profiles.map((sensor) => (
              <tr key={sensor.key}>
                <th scope="row">{sensor.label} <small>({sensor.unit})</small></th>
                <td>{fixed(sensor.vacant, 1)}</td>
                <td>{sensor.occupied === null ? "N/A" : fixed(sensor.occupied, 1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {evidence && (
        <section data-marimo-lens-inputs="report-model">
          <h2>Model evidence</h2>
          <p>At threshold {fixed(evidence.threshold, 2)}, the score classifies {percent(evidence.accuracy)} of these training readings correctly.</p>
        </section>
      )}
    </article>
  );
};
