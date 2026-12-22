import {
  AreaSeries,
  Axis,
  Chart,
  LineSeries,
  Position,
  ScaleType,
  Settings,
  type PartialTheme,
} from "@elastic/charts";
import { useEffect, useState } from "react";
import "@elastic/charts/dist/theme_only_light.css";
import { boundedLabel } from "./accessibility";
import { formatObserved, formatTimestamp } from "./formatters";
import { availabilityLabels, evidenceLabels } from "./semantics";
import { StateKey } from "./StateKey";
import { visualizationLimits } from "./tokens";
import type {
  AnomalyEvidence,
  ChangeAnnotation,
  Threshold,
  TimeSeriesModel,
} from "./types";
/** Canvas charts cannot read CSS variables, so resolve the theme tokens and re-resolve on theme change. */
function useTokenColors() {
  const read = () => {
    if (typeof document === "undefined") return {} as Record<string, string>;
    const style = getComputedStyle(document.documentElement);
    const names = [
      "--evidence-measured",
      "--evidence-forecast",
      "--state-critical",
      "--state-measured-zero",
      "--color-text-muted",
      "--color-border",
      "--color-border-subtle",
      "--color-surface-1",
    ];
    return Object.fromEntries(
      names.map((n) => [n, style.getPropertyValue(n).trim()]),
    );
  };
  const [colors, setColors] = useState(read);
  useEffect(() => {
    const observer = new MutationObserver(() => setColors(read()));
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme", "data-density"],
    });
    return () => observer.disconnect();
  }, []);
  return colors;
}
const orUndefined = (v?: string) => (v ? v : undefined);
export function TimeSeries({
  series,
  label,
  anomalies = [],
  changes = [],
  thresholds = [],
}: {
  series: readonly TimeSeriesModel[];
  label: string;
  anomalies?: readonly AnomalyEvidence[];
  changes?: readonly ChangeAnnotation[];
  thresholds?: readonly Threshold[];
}) {
  series.forEach((s) => {
    if (s.points.length > visualizationLimits.timeSeriesPointsPerSeries)
      throw new Error(
        `Series ${s.id} exceeds ${visualizationLimits.timeSeriesPointsPerSeries} point limit`,
      );
  });
  const colors = useTokenColors();
  const theme: PartialTheme = {
    background: { color: orUndefined(colors["--color-surface-1"]) },
    axes: {
      tickLabel: { fill: orUndefined(colors["--color-text-muted"]) },
      axisLine: { stroke: orUndefined(colors["--color-border"]) },
      gridLine: {
        horizontal: { stroke: orUndefined(colors["--color-border-subtle"]) },
        vertical: { stroke: orUndefined(colors["--color-border-subtle"]) },
      },
      tickLine: { stroke: orUndefined(colors["--color-border"]) },
    },
  };
  const bandOf = (s: TimeSeriesModel) =>
    s.points.map((p) => ({
      time: p.time,
      lower:
        p.expectedLower != null && p.expectedUpper != null
          ? p.expectedLower
          : null,
      upper:
        p.expectedLower != null && p.expectedUpper != null
          ? p.expectedUpper
          : null,
    }));
  const hasBand = (s: TimeSeriesModel) =>
    s.points.some((p) => p.expectedLower != null && p.expectedUpper != null);
  return (
    <figure className="viz-time-series">
      <div className="viz-chart" aria-hidden="true">
        <Chart>
          <Settings showLegend={false} theme={theme} />
          <Axis id="time" position={Position.Bottom} />
          <Axis id="value" position={Position.Left} />
          {series.filter(hasBand).map((s) => (
            <AreaSeries
              key={`${s.id}-band`}
              id={`${s.id}-band`}
              name={`${boundedLabel(s.label)} expected range`}
              xScaleType={ScaleType.Time}
              yScaleType={ScaleType.Linear}
              xAccessor="time"
              yAccessors={["upper"]}
              y0Accessors={["lower"]}
              data={bandOf(s)}
              color={orUndefined(colors["--evidence-forecast"])}
              areaSeriesStyle={{
                area: { opacity: 0.18 },
                line: { visible: true, strokeWidth: 1 },
                point: { visible: "never" },
              }}
            />
          ))}
          {series.map((s) => (
            <LineSeries
              key={s.id}
              id={s.id}
              name={`${boundedLabel(s.label)} — ${evidenceLabels[s.points[0]?.kind ?? "measured"]}`}
              xScaleType={ScaleType.Time}
              yScaleType={ScaleType.Linear}
              xAccessor="time"
              yAccessors={["value"]}
              color={orUndefined(colors["--evidence-measured"])}
              data={s.points.map((p) => ({ time: p.time, value: p.value }))}
            />
          ))}
          {series
            .filter((s) =>
              s.points.some((p) => p.value === 0 && !p.availability),
            )
            .map((s) => (
              <LineSeries
                key={`${s.id}-zero`}
                id={`${s.id}-zero`}
                name={`${boundedLabel(s.label)} measured zero`}
                xScaleType={ScaleType.Time}
                yScaleType={ScaleType.Linear}
                xAccessor="time"
                yAccessors={["value"]}
                color={orUndefined(colors["--state-measured-zero"])}
                lineSeriesStyle={{
                  line: { visible: false },
                  point: {
                    visible: "always",
                    radius: 4,
                    strokeWidth: 2,
                    fill: orUndefined(colors["--color-border-subtle"]),
                  },
                }}
                data={s.points
                  .filter((p) => p.value === 0 && !p.availability)
                  .map((p) => ({ time: p.time, value: 0 }))}
              />
            ))}
          {series
            .filter((s) => s.points.some((p) => p.breached && p.value != null))
            .map((s) => (
              <LineSeries
                key={`${s.id}-breach`}
                id={`${s.id}-breach`}
                name={`${boundedLabel(s.label)} breach`}
                xScaleType={ScaleType.Time}
                yScaleType={ScaleType.Linear}
                xAccessor="time"
                yAccessors={["value"]}
                color={orUndefined(colors["--state-critical"])}
                lineSeriesStyle={{
                  line: { visible: false },
                  point: {
                    visible: "always",
                    radius: 6,
                    strokeWidth: 3,
                    fill: orUndefined(colors["--color-text-muted"]),
                  },
                }}
                data={s.points
                  .filter((p) => p.breached && p.value != null)
                  .map((p) => ({ time: p.time, value: p.value }))}
              />
            ))}
        </Chart>
      </div>
      <figcaption>
        <strong>{label}</strong>
        <StateKey series={series} />
        <span>
          {" "}
          Missing observations render as gaps. Forecast evidence is labelled
          separately and never converted to measured evidence.
        </span>
        <details>
          <summary>Accessible data table</summary>
          <table>
            <thead>
              <tr>
                <th>Series</th>
                <th>Timestamp (UTC)</th>
                <th>Value</th>
                <th>Evidence</th>
              </tr>
            </thead>
            <tbody>
              {series.flatMap((s) =>
                s.points.map((p, i) => (
                  <tr key={`${s.id}-${i}`}>
                    <th>{s.label}</th>
                    <td>{formatTimestamp(p.time)}</td>
                    <td>{formatObserved(p.value, s.unit)}</td>
                    <td>
                      {evidenceLabels[p.kind]}
                      {p.availability && p.availability !== "available"
                        ? ` · ${availabilityLabels[p.availability]}`
                        : ""}
                      {p.breached ? " · Breach" : ""}
                      {p.expectedLower != null && p.expectedUpper != null
                        ? ` · Expected ${p.expectedLower}–${p.expectedUpper}`
                        : ""}
                    </td>
                  </tr>
                )),
              )}
            </tbody>
          </table>
        </details>
        {thresholds.length > 0 && (
          <p>
            Thresholds:{" "}
            {thresholds.map((t) => `${t.label} ${t.value}`).join(", ")}
          </p>
        )}
        {anomalies.length > 0 && (
          <ul aria-label="Anomaly evidence">
            {anomalies.map((a, i) => (
              <li key={`${a.time}-${i}`}>
                {formatTimestamp(a.time)} — Anomaly
                {a.score == null ? "" : ` score ${a.score}`}
                {a.detector ? ` · ${a.detector}` : ""}
                {a.reason ? ` · ${boundedLabel(a.reason)}` : ""}
              </li>
            ))}
          </ul>
        )}
        {changes.length > 0 && (
          <ul aria-label="Change annotations">
            {changes.map((c) => (
              <li key={c.id}>
                {formatTimestamp(c.time)} — {c.kind}: {boundedLabel(c.label)}.
                Temporal proximity does not imply causality.
              </li>
            ))}
          </ul>
        )}
      </figcaption>
    </figure>
  );
}
