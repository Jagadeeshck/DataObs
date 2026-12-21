export const preferenceKey = "dataobs.console.preferences.v1";
export const preferencesChangedEvent = "dataobs:preferences-changed";
export type ThemeName = "dark" | "light";
export type DensityName = "comfortable" | "compact";
type StoredPreferences = Record<string, unknown>;

export function readStoredPreferences(): StoredPreferences {
  try {
    const value = JSON.parse(localStorage.getItem(preferenceKey) ?? "{}");
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}
/** Merge into the shared preferences record so other writers keep their fields. */
export function writeStoredPreferences(patch: StoredPreferences) {
  try {
    localStorage.setItem(
      preferenceKey,
      JSON.stringify({ ...readStoredPreferences(), ...patch }),
    );
  } catch {
    /* storage unavailable: presentation preferences are best effort */
  }
  window.dispatchEvent(new Event(preferencesChangedEvent));
}
/** Stored explicit choice wins; otherwise follow the OS, and stay dark when it has no preference. */
export function resolveTheme(stored = readStoredPreferences()): ThemeName {
  if (stored.theme === "dark" || stored.theme === "light") return stored.theme;
  return typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: light)").matches
    ? "light"
    : "dark";
}
export function resolveDensity(stored = readStoredPreferences()): DensityName {
  return stored.density === "compact" ? "compact" : "comfortable";
}
export function applyPreferences() {
  const stored = readStoredPreferences();
  const root = document.documentElement;
  root.dataset.theme = resolveTheme(stored);
  root.dataset.density = resolveDensity(stored);
}
if (typeof document !== "undefined") applyPreferences();
