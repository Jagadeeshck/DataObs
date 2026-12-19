import type { ReactNode } from "react";
export type EvidenceState =
  | "healthy"
  | "warning"
  | "critical"
  | "unknown"
  | "not_configured"
  | "unavailable"
  | "stale"
  | "partial";
export function HealthBadge({ state }: { state: EvidenceState }) {
  return (
    <span
      className={`health ${state}`}
      aria-label={`Evidence state: ${state.replace("_", " ")}`}
    >
      ● {state.replace("_", " ")}
    </span>
  );
}
export function MetricCard({
  label,
  value,
  className,
}: {
  label: string;
  value: ReactNode | null | undefined;
  className?: string;
}) {
  return (
    <div className={className ? `metric-card ${className}` : "metric-card"}>
      <strong>{value ?? "Unknown"}</strong>
      <span>{label}</span>
    </div>
  );
}
export function DataStatusBanner({
  state,
  children,
  requestId,
}: {
  state: EvidenceState;
  children: ReactNode;
  requestId?: string;
}) {
  return (
    <div
      className={`data-status ${state}`}
      role={state === "critical" ? "alert" : "status"}
    >
      <HealthBadge state={state} /> <span>{children}</span>
      {requestId && <small>Request ID: {requestId}</small>}
    </div>
  );
}
export function LoadingSkeleton({
  label = "Loading evidence…",
}: {
  label?: string;
}) {
  return (
    <div className="loading-skeleton" role="status">
      {label}
    </div>
  );
}
export function ErrorState({
  message,
  retry,
  requestId,
}: {
  message: string;
  retry?: () => void;
  requestId?: string;
}) {
  return (
    <DataStatusBanner state="unavailable" requestId={requestId}>
      {message} {retry && <button onClick={retry}>Retry</button>}
    </DataStatusBanner>
  );
}
export function EmptyState({
  title,
  children,
}: {
  title: string;
  children?: ReactNode;
}) {
  return (
    <section className="empty-state">
      <h2>{title}</h2>
      {children}
    </section>
  );
}
/** Relative wording for an ISO instant; the caller keeps the full ISO value in `title`. */
export function formatRelativeTime(value: string, now: number = Date.now()) {
  const time = Date.parse(value);
  if (Number.isNaN(time)) return undefined;
  const seconds = Math.round((now - time) / 1000);
  const abs = Math.abs(seconds);
  const unit =
    abs < 45
      ? "just now"
      : abs < 3600
        ? `${Math.round(abs / 60)}m`
        : abs < 86400
          ? `${Math.round(abs / 3600)}h`
          : abs < 30 * 86400
            ? `${Math.round(abs / 86400)}d`
            : undefined;
  if (unit === undefined) return new Date(time).toLocaleDateString();
  if (unit === "just now") return unit;
  return seconds >= 0 ? `${unit} ago` : `in ${unit}`;
}
/** Renders an ISO timestamp as relative time with the full ISO value in the title. Non-ISO text is shown unchanged. */
export function RelativeTime({ value }: { value: string }) {
  const relative = formatRelativeTime(value);
  if (relative === undefined) return <time>{value}</time>;
  return (
    <time dateTime={value} title={value}>
      {relative}
    </time>
  );
}
