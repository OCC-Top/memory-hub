// Theme preference: "light" | "dark" | "system", persisted in localStorage.
// The resolved theme is written to <html data-theme="..."> before the app mounts.
import { ref } from "vue";

const STORAGE_KEY = "mh-theme";
const CHOICES = ["light", "dark", "system"];
const media =
  typeof window !== "undefined" && window.matchMedia
    ? window.matchMedia("(prefers-color-scheme: dark)")
    : null;

export const themePref = ref("system");
export const resolvedTheme = ref("light");

function apply() {
  const resolved =
    themePref.value === "system" ? (media?.matches ? "dark" : "light") : themePref.value;
  document.documentElement.dataset.theme = resolved;
  resolvedTheme.value = resolved;
}

export function setTheme(choice) {
  if (!CHOICES.includes(choice)) return;
  themePref.value = choice;
  try {
    localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    /* storage unavailable */
  }
  apply();
}

/** Call once before mounting to avoid a flash of the wrong theme. */
export function initTheme() {
  let stored = null;
  try {
    stored = localStorage.getItem(STORAGE_KEY);
  } catch {
    /* ignore */
  }
  themePref.value = CHOICES.includes(stored) ? stored : "system";
  apply();
  const onChange = () => themePref.value === "system" && apply();
  if (media?.addEventListener) media.addEventListener("change", onChange);
  else media?.addListener?.(onChange);
}

export function useTheme() {
  return { themePref, resolvedTheme, setTheme };
}
