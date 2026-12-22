import { trendSummary } from "./accessibility";
export function Sparkline({
  values,
  label,
  maxPoints = 50,
  emptyLabel,
}: {
  values: readonly (number | null)[];
  label: string;
  maxPoints?: number;
  /** When set and no value was observed, shows a dashed baseline and this visible text instead of an empty chart. */
  emptyLabel?: string;
}) {
  const data = values.slice(-maxPoints);
  const observed = data.filter((v): v is number => v !== null);
  if (emptyLabel && observed.length === 0)
    return (
      <figure className="viz-sparkline viz-sparkline--empty">
        <svg
          viewBox="0 0 100 24"
          role="img"
          aria-label={`${label}. ${emptyLabel}`}
        >
          <path d="M0 12 L100 12" vectorEffect="non-scaling-stroke" />
        </svg>
        <figcaption>{emptyLabel}</figcaption>
      </figure>
    );
  const min = Math.min(...observed),
    max = Math.max(...observed),
    span = max - min || 1;
  let path = "";
  data.forEach((v, i) => {
    if (v === null) {
      path = "" + path;
      return;
    }
    const x = data.length === 1 ? 50 : (i / (data.length - 1)) * 100,
      y = 22 - ((v - min) / span) * 20;
    path += `${path.endsWith(" ") || !path ? "M" : " L"}${x} ${y}`;
  });
  return (
    <figure className="viz-sparkline">
      <svg
        viewBox="0 0 100 24"
        role="img"
        aria-label={`${label}. ${trendSummary(data)}`}
      >
        <path d={path} vectorEffect="non-scaling-stroke" />
      </svg>
      <figcaption className="sr-only">{trendSummary(data)}</figcaption>
    </figure>
  );
}
