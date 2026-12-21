import { stateTokens, type StateName } from "../../visualization/tokens";

/** Colour plus icon plus text, so state never depends on colour alone. */
export function StateChip({ state }: { state: StateName }) {
  const t = stateTokens[state];
  return (
    <span className={`dp-chip dp-chip--${state}`}>
      <span aria-hidden="true">{t.icon}</span> {t.label}
    </span>
  );
}
