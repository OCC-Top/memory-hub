// Minimal reactive i18n for Memory Hub (no external dependency).
import { ref } from "vue";
import messages from "./messages.js";

const STORAGE_KEY = "mh-locale";
const FALLBACK = "zh-CN";

export const LOCALES = [
  { code: "zh-CN", label: "中文", intl: "zh-CN", html: "zh-CN" },
  { code: "en", label: "English", intl: "en-US", html: "en" },
  { code: "fr", label: "Français", intl: "fr-FR", html: "fr" },
];

export const locale = ref(FALLBACK);

const meta = (code) => LOCALES.find((l) => l.code === code) || LOCALES[0];

function lookup(dict, key) {
  let v = dict;
  for (const part of key.split(".")) {
    if (v == null) return undefined;
    v = v[part];
  }
  return typeof v === "string" ? v : undefined;
}

/** Translate `key`, interpolating `{name}` placeholders from `params`. */
export function t(key, params) {
  const s =
    lookup(messages[locale.value], key) ?? lookup(messages[FALLBACK], key) ?? key;
  return params
    ? s.replace(/\{(\w+)\}/g, (m, k) => (params[k] ?? m).toString())
    : s;
}

/** Translate if the key exists, otherwise return `fallback` (e.g. raw server value). */
export function te(key, fallback) {
  return lookup(messages[locale.value], key) ?? lookup(messages[FALLBACK], key) ?? fallback;
}

/** Locale-aware short date-time. Accepts unix seconds or anything Date can parse. */
export function formatTime(v) {
  if (!v) return "—";
  return new Date(typeof v === "number" ? v * 1000 : v).toLocaleString(
    meta(locale.value).intl,
    { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" },
  );
}

function applyDocument() {
  document.documentElement.lang = meta(locale.value).html;
  document.title = t("app.title");
}

export function setLocale(code) {
  if (!messages[code]) return;
  locale.value = code;
  try {
    localStorage.setItem(STORAGE_KEY, code);
  } catch {
    /* storage unavailable: keep in memory only */
  }
  applyDocument();
}

function detect() {
  for (const lang of navigator.languages || [navigator.language || ""]) {
    const l = String(lang).toLowerCase();
    if (l.startsWith("zh")) return "zh-CN";
    if (l.startsWith("en")) return "en";
    if (l.startsWith("fr")) return "fr";
  }
  return FALLBACK;
}

/** Call once before mounting. Uses stored choice, else detects on first visit. */
export function initLocale() {
  let stored = null;
  try {
    stored = localStorage.getItem(STORAGE_KEY);
  } catch {
    /* ignore */
  }
  if (stored && messages[stored]) {
    locale.value = stored;
    applyDocument();
  } else {
    setLocale(detect());
  }
}

export function useI18n() {
  return { t, te, locale, setLocale, formatTime, LOCALES };
}
