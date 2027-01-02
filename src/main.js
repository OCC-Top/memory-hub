import { createApp } from "vue";
import App from "./App.vue";
import "./style.css";
import { initTheme } from "./composables/theme.js";
import { initLocale } from "./i18n/index.js";

// Apply persisted theme and language before the first render (CSP forbids inline scripts).
initTheme();
initLocale();
createApp(App).mount("#app");
