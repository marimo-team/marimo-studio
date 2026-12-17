import { DataTable } from "../pdf/components/data-table/data-table.tsx";
import { PdfGraph } from "../pdf/components/graph/graph.tsx";
import { KeyValue } from "../pdf/components/key-value/key-value.tsx";
import { PageNumber } from "../pdf/components/page-number/page-number.tsx";
import { Text } from "../pdf/components/text/text.tsx";
import { PdfcnThemeProvider } from "../pdf/components/theme-provider.tsx";
import { Document, Page, StyleSheet, View } from "../pdf/lib/pdf-primitives.tsx";
import { dayLabel, fixed, grouped, momentLabel, percent, weekday } from "./format.ts";
import { chartColors, fieldReportTheme as theme } from "./theme.ts";
import type { OccupancyAnalysis, ThresholdEvidence } from "./types.ts";

const { colors, spacing, typography } = theme;
const display = { fontFamily: typography.heading.fontFamily, lineHeight: 1.15 };
const rule = { borderBottomWidth: 0.5, borderBottomColor: colors.border };
const styles = StyleSheet.create({
  page: {
    backgroundColor: colors.background,
    boxSizing: "border-box",
    minHeight: 841,
    paddingBottom: spacing.page.marginBottom,
    paddingLeft: spacing.page.marginLeft,
    paddingRight: spacing.page.marginRight,
    paddingTop: spacing.page.marginTop,
    position: "relative",
  },
  pageBreak: { breakAfter: "page" },
  running: { ...rule, flexDirection: "row", justifyContent: "space-between", paddingBottom: 9, alignItems: "center" },
  label: { color: colors.accent, fontSize: 8, letterSpacing: 1.1, fontWeight: 600, textTransform: "uppercase" },
  small: { color: colors.mutedForeground, fontSize: 9 },
  title: { ...display, fontSize: 35, marginTop: 24, marginBottom: 5 },
  heading: { ...display, fontSize: 19, marginBottom: 6 },
  row: { flexDirection: "row", gap: 24 },
  col: { flex: 1 },
  section: { marginTop: 24 },
  metrics: { ...rule, flexDirection: "row", paddingBottom: 21, marginTop: 24 },
  figure: { ...display, fontSize: 30, marginBottom: 1 },
  footer: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    position: "absolute",
    bottom: 34,
    left: spacing.page.marginLeft,
    right: spacing.page.marginRight,
    borderTopColor: colors.border,
    borderTopWidth: 0.5,
    paddingTop: 9,
  },
});

type Summary = OccupancyAnalysis["summary"];

const Header = ({ summary, title, children }: { summary: Summary; title: string; children: string }) => (
  <>
    <View style={styles.running}>
      <Text style={styles.label} noMargin>{summary.room} / Field report</Text>
      <Text style={styles.small} noMargin>{summary.scope_label}</Text>
    </View>
    <Text style={styles.title}>{title}</Text>
    <Text color="info" noMargin>{children}</Text>
  </>
);

const Footer = () => (
  <View style={styles.footer}>
    <Text style={styles.small} noMargin>L. Candanedo, UCI Occupancy Detection (CC BY 4.0)</Text>
    <View style={{ width: 50 }}>
      <PageNumber size="xs" align="right" format="{page} / {total}" />
    </View>
  </View>
);

const hours = Array.from({ length: 24 }, (_, hour) => hour.toString().padStart(2, "0"));

const HourlyProfile = ({ analysis }: { analysis: OccupancyAnalysis }) => {
  const readings = new Map(analysis.hourly_room_profile.map((row) => [row.timestamp.slice(0, 13), row.occupancy_rate]));
  return (
    <View style={styles.section}>
      <Text style={styles.heading}>Occupancy by hour</Text>
      <Text style={styles.small}>
        Darker green marks a higher occupied share. Gray marks vacant hours. Blank hours have no readings.
      </Text>
      <View style={{ flexDirection: "row", marginTop: 8, marginBottom: 4 }}>
        <Text style={{ ...styles.small, width: 68 }} noMargin>Day</Text>
        {hours.filter((_, index) => index % 3 === 0).map((hour) => (
          <Text key={hour} style={{ ...styles.small, width: 48, paddingLeft: 2 }} noMargin>{hour}</Text>
        ))}
        <Text style={{ ...styles.small, flex: 1 }} align="right" noMargin>Daily</Text>
      </View>
      {analysis.daily_room_profile.map((row) => (
        <View key={row.day} style={{ flexDirection: "row", alignItems: "center", height: 25 }}>
          <Text style={{ width: 68, fontSize: 9 }} noMargin>{weekday(row.day)} {dayLabel(row.day)}</Text>
          {hours.map((hour) => {
            const share = readings.get(`${row.day}T${hour}`);
            const shade = share === undefined
              ? colors.background
              : share === 0
              ? "#eaedea"
              : share < 0.33
              ? "#b3d5c8"
              : share < 0.67
              ? "#66a496"
              : colors.accent;
            return <View key={hour} style={{ width: 15, height: 22, marginRight: 1, backgroundColor: shade }} />;
          })}
          <Text style={{ flex: 1, fontSize: 9 }} align="right" noMargin>{percent(row.occupancy_rate)}</Text>
        </View>
      ))}
    </View>
  );
};

const thresholdLabel = (row: ThresholdEvidence) => fixed(row.threshold, 1);

/** Thresholds on the 0.1 grid, so the chart labels stay legible. */
const tenths = (rows: readonly ThresholdEvidence[]) =>
  rows.filter((row) => Math.abs(row.threshold * 10 - Math.round(row.threshold * 10)) < 1e-6);

/** Three A4 pages that lay out the notebook's `occupancy_analysis` snapshot. */
export const OccupancyReport = ({ analysis }: { analysis: OccupancyAnalysis }) => {
  const { summary, model } = analysis;
  const occupied = summary.occupied > 0;
  const selected = model.evidence.find((row) => Math.abs(row.threshold - model.default_threshold) < 1e-6);
  if (selected === undefined) {
    throw new Error(`The model evidence has no row at threshold ${model.default_threshold}.`);
  }
  const busiest = analysis.profile_summary.highest_occupancy_day;
  const widest = analysis.profile_summary.widest_sensor_separation;
  const period = `${momentLabel(summary.period_start)} – ${momentLabel(summary.period_end)}`;
  const threshold = fixed(selected.threshold, 2);

  return (
    <PdfcnThemeProvider theme={theme}>
      <Document title={`${summary.room} occupancy field report`}>
        <Page size="A4" style={[styles.page, styles.pageBreak]}>
          <Header title="Room occupancy" summary={summary}>
            {`${period}, ${summary.period_end.slice(0, 4)}   /   ${
              grouped(summary.observations)
            } readings at ${summary.reading_interval_minutes}-minute intervals`}
          </Header>

          <View style={styles.metrics}>
            <View style={styles.col}>
              <Text style={{ ...styles.figure, color: colors.accent }}>{percent(summary.occupancy_rate)}</Text>
              <Text noMargin>Occupied share</Text>
              <Text style={styles.small} noMargin>{grouped(summary.occupied)} occupied readings</Text>
            </View>
            <View style={styles.col}>
              <Text style={styles.figure}>{fixed(summary.estimated_occupied_hours, 1)} h</Text>
              <Text noMargin>Estimated occupied time</Text>
              <Text style={styles.small} noMargin>
                {grouped(summary.observations - summary.occupied)} vacant readings
              </Text>
            </View>
            <View style={styles.col}>
              <Text style={styles.figure}>{percent(selected.accuracy)}</Text>
              <Text noMargin>Score accuracy</Text>
              <Text style={styles.small} noMargin>At threshold {threshold}</Text>
            </View>
          </View>
          <HourlyProfile analysis={analysis} />

          <View style={[styles.section, { borderTopWidth: 0.5, borderTopColor: colors.border, paddingTop: 20 }]}>
            <Text style={styles.heading}>Room use and sensor readings</Text>
            <Text>
              {occupied
                ? `${weekday(busiest.day)} ${
                  dayLabel(busiest.day)
                } had the highest occupied share. The room was in use for ${percent(busiest.occupancy_rate)} of ${
                  grouped(busiest.observations)
                } readings.`
                : `All ${
                  grouped(summary.observations)
                } readings show a vacant room. The sensor averages describe vacant conditions alone.`}
            </Text>
            {widest && (
              <Text>
                {`${widest.label} showed the largest gap between occupied and vacant conditions. The two means differed by ${
                  percent(widest.relative_separation ?? 0, 0)
                } of its observed range.`}
              </Text>
            )}
            <Text>
              {occupied
                ? `At a threshold of ${threshold}, the score detected ${
                  percent(selected.recall)
                } of occupied readings with ${percent(selected.precision)} precision.`
                : `At a threshold of ${threshold}, the score classified ${
                  grouped(selected.false_positive)
                } vacant readings as occupied. Recall requires at least one occupied reading.`}
            </Text>
          </View>
          <Footer />
        </Page>

        <Page size="A4" style={[styles.page, styles.pageBreak]}>
          <Header title="Sensor conditions" summary={summary}>
            {occupied
              ? "Separation measures the gap between the occupied and vacant means as a share of each sensor’s observed range."
              : "All readings show a vacant room. The occupied mean and separation require readings in both room states."}
          </Header>
          <View style={{ marginTop: 15 }}>
            <DataTable
              variant="line"
              size="compact"
              columns={[
                { header: "Sensor", key: "label" },
                { align: "right", header: "Vacant mean", key: "vacant" },
                { align: "right", header: "Occupied mean", key: "occupied" },
                { align: "right", header: "Observed range", key: "range" },
                { align: "right", header: "Separation", key: "separation" },
              ]}
              data={analysis.sensor_profiles.map((sensor) => {
                const digits = sensor.key === "Temperature" || sensor.key === "Humidity" ? 1 : 0;
                const value = (reading: number) => `${fixed(reading, digits)} ${sensor.unit}`;
                return {
                  label: sensor.label,
                  occupied: sensor.occupied === null ? "–" : value(sensor.occupied),
                  range: `${fixed(sensor.minimum, digits)}–${fixed(sensor.maximum, digits)} ${sensor.unit}`,
                  separation: sensor.relative_separation === null ? "–" : percent(sensor.relative_separation, 0),
                  vacant: value(sensor.vacant),
                };
              })}
            />
          </View>
          <View style={styles.section}>
            <Text style={styles.heading}>Daily mean carbon dioxide (ppm)</Text>
            <PdfGraph
              variant="line"
              data={analysis.daily_room_profile.map((row) => ({
                label: `${weekday(row.day)} ${row.day.slice(-2)}`,
                value: Math.round(row.mean_co2),
              }))}
              colors={[colors.accent]}
              showDots
              showGrid
              legend="none"
              yTicks={4}
              height={128}
              fullWidth
              containerPadding={0}
              wrapperPadding={0}
            />
          </View>
          <View style={styles.section}>
            <Text style={styles.heading}>Daily register</Text>
            <DataTable
              variant="line"
              size="compact"
              columns={[
                { header: "Day", key: "day" },
                { align: "right", header: "Readings", key: "observations" },
                { align: "right", header: "Occupied", key: "occupied" },
                { align: "right", header: "Share", key: "share" },
                { align: "right", header: "Mean CO₂", key: "meanCo2" },
                { align: "right", header: "Peak CO₂", key: "peakCo2" },
                { align: "right", header: "Mean temp", key: "temperature" },
              ]}
              data={analysis.daily_room_profile.map((row) => ({
                day: `${weekday(row.day)} ${dayLabel(row.day)}`,
                meanCo2: `${grouped(row.mean_co2)} ppm`,
                observations: grouped(row.observations),
                occupied: grouped(row.occupied),
                peakCo2: `${grouped(row.peak_co2)} ppm`,
                share: percent(row.occupancy_rate),
                temperature: `${fixed(row.mean_temperature, 1)} °C`,
              }))}
              footer={{
                day: "Total",
                observations: grouped(summary.observations),
                occupied: grouped(summary.occupied),
                share: percent(summary.occupancy_rate),
              }}
            />
          </View>
          <Footer />
        </Page>

        <Page size="A4" style={styles.page}>
          <Header title="Occupancy score" summary={summary}>
            {`The score combines scaled light and CO₂ readings. A score of ${threshold} or higher predicts occupancy. The results measure performance on the same readings used to set the scales.`}
          </Header>
          <View style={[styles.row, styles.section]}>
            <View style={styles.col}>
              <Text style={styles.heading}>Score calculation</Text>
              <Text color="accent" weight="medium">
                {`Score = ${fixed(model.light_weight, 1)} × light + ${fixed(model.co2_weight, 1)} × CO₂`}
              </Text>
              <KeyValue
                size="sm"
                divided
                dividerThickness={0.5}
                items={[
                  { key: "Light scale", value: `0–${grouped(model.normalization.light_max)} lux` },
                  {
                    key: "CO₂ scale",
                    value: `${grouped(model.normalization.co2_min)}–${grouped(model.normalization.co2_max)} ppm`,
                  },
                  { key: "Upper limit", value: `${percent(model.normalization_quantile, 0)} quantile` },
                ]}
              />
            </View>
            <View style={styles.col}>
              <Text style={styles.heading}>{`At threshold ${threshold}`}</Text>
              <KeyValue
                size="sm"
                divided
                dividerThickness={0.5}
                items={[
                  { key: "Correctly marked occupied", value: grouped(selected.true_positive) },
                  {
                    key: "Marked occupied in error",
                    value: grouped(selected.false_positive),
                    valueColor: chartColors.recall,
                  },
                  {
                    key: "Marked vacant in error",
                    value: grouped(selected.false_negative),
                    valueColor: chartColors.recall,
                  },
                  { key: "Correctly marked vacant", value: grouped(selected.true_negative) },
                  { key: "Accuracy", value: percent(selected.accuracy) },
                  { key: "Recall", value: occupied ? percent(selected.recall) : "–" },
                ]}
              />
            </View>
          </View>

          <View style={styles.section}>
            <Text style={styles.heading}>Performance by threshold (%)</Text>
            <PdfGraph
              variant="line"
              data={[
                {
                  name: "Accuracy",
                  color: chartColors.accuracy,
                  data: tenths(model.evidence).map((row) => ({
                    label: thresholdLabel(row),
                    value: Math.round(row.accuracy * 1000) / 10,
                  })),
                },
                {
                  name: "Precision",
                  color: chartColors.precision,
                  data: tenths(model.evidence).map((row) => ({
                    label: thresholdLabel(row),
                    value: Math.round(row.precision * 1000) / 10,
                  })),
                },
                // Recall requires at least one occupied reading.
                ...(occupied
                  ? [{
                    name: "Recall",
                    color: chartColors.recall,
                    data: tenths(model.evidence).map((row) => ({
                      label: thresholdLabel(row),
                      value: Math.round(row.recall * 1000) / 10,
                    })),
                  }]
                  : []),
              ]}
              legend="bottom"
              showGrid
              yTicks={5}
              height={135}
              fullWidth
              containerPadding={0}
              wrapperPadding={0}
              noWrap
            />
          </View>

          <View style={{ marginTop: 16 }}>
            <Text style={styles.heading}>Errors farthest from the threshold</Text>
            {selected.errors.length === 0
              ? (
                <Text variant="sm" color="mutedForeground">
                  Every reading in this scope is classified correctly at this threshold.
                </Text>
              )
              : (
                <DataTable
                  variant="line"
                  size="compact"
                  columns={[
                    { header: "Reading", key: "reading" },
                    { header: "Outcome", key: "outcome", width: "28%" },
                    { align: "right", header: "Light", key: "light" },
                    { align: "right", header: "CO₂", key: "co2" },
                    { align: "right", header: "Score", key: "score" },
                    { align: "right", header: "Distance", key: "distance" },
                  ]}
                  data={selected.errors.slice(0, 5).map((row) => ({
                    co2: `${grouped(row.CO2)} ppm`,
                    distance: fixed(row.distance, 2),
                    light: `${grouped(row.Light)} lux`,
                    outcome: row.outcome === "false positive" ? "Marked occupied in error" : "Marked vacant in error",
                    reading: momentLabel(row.date.replace("T", " ")),
                    score: fixed(row.score, 2),
                  }))}
                />
              )}
          </View>
          <Footer />
        </Page>
      </Document>
    </PdfcnThemeProvider>
  );
};
