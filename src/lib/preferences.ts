/**
 * Browser preferences shared by the settings dialog and their consumers.
 *
 * Writes go through `writePreference`, which dispatches a window CustomEvent so
 * mounted consumers (the composer's mode hook, the artifacts sidebar) update
 * live without a reload. Storage failures are swallowed: the choice just won't
 * survive reloads.
 */
export const THEME_STORAGE_KEY = "smart-cyto:theme";
export const MODE_STORAGE_KEY = "smart-cyto:agent-mode";
export const ARTIFACT_PANEL_COLLAPSED_KEY = "smart-cyto:artifact-panel-collapsed";

const PREFERENCE_CHANGE_EVENT = "smart-cyto:preference-change";

export function readPreference(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    // localStorage unavailable — fall through to the default
    return null;
  }
}

export function notifyPreferenceChange(key: string): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent(PREFERENCE_CHANGE_EVENT, { detail: key }));
}

export function writePreference(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // localStorage unavailable — the choice just won't survive reloads
  }
  notifyPreferenceChange(key);
}

export function subscribePreferenceChange(key: string, listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  const handler = (event: Event) => {
    if ((event as CustomEvent<string>).detail === key) listener();
  };
  window.addEventListener(PREFERENCE_CHANGE_EVENT, handler);
  return () => window.removeEventListener(PREFERENCE_CHANGE_EVENT, handler);
}
