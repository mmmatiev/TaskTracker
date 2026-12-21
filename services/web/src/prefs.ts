export type ThemeChoice = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

const THEME_KEY = "axis.theme";
const SPLIT_KEY = "axis.split";
const media = window.matchMedia("(prefers-color-scheme: dark)");
const listeners = new Set<(theme: ResolvedTheme) => void>();

let choice: ThemeChoice = "light";

function isTheme(value: string | null): value is ThemeChoice {
  return value === "light" || value === "dark" || value === "system";
}

export function loadTheme(): ThemeChoice {
  try {
    const stored = localStorage.getItem(THEME_KEY);
    if (isTheme(stored)) return stored;
  } catch {
    /* Local storage can be unavailable. */
  }
  const query = new URLSearchParams(location.search).get("theme");
  return isTheme(query) ? query : "light";
}

export function loadSplit() {
  try {
    const stored = Number(localStorage.getItem(SPLIT_KEY));
    if (Number.isFinite(stored) && stored >= 20 && stored <= 80) return stored;
  } catch {
    /* Local storage can be unavailable. */
  }
  return 48;
}

export function saveTheme(next: ThemeChoice) {
  choice = next;
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch {
    /* Preference stays in memory for this session. */
  }
  applyTheme(next);
}

export function saveSplit(next: number) {
  const value = Math.max(20, Math.min(80, next));
  try {
    localStorage.setItem(SPLIT_KEY, String(value));
  } catch {
    /* Preference stays in memory for this session. */
  }
  return value;
}

export function resolvedTheme(next: ThemeChoice = choice): ResolvedTheme {
  if (next === "system") return media.matches ? "dark" : "light";
  return next;
}

export function applyTheme(next: ThemeChoice) {
  choice = next;
  const resolved = resolvedTheme(next);
  document.documentElement.dataset.theme = resolved;
  document.documentElement.style.colorScheme = resolved;
  listeners.forEach((listener) => listener(resolved));
}

export function subscribeTheme(listener: (theme: ResolvedTheme) => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

choice = loadTheme();
applyTheme(choice);
media.addEventListener("change", () => {
  if (choice === "system") applyTheme("system");
});
