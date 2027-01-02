<script setup>
import { Sun, Moon, Monitor, Languages } from "@lucide/vue";
import { useI18n } from "../i18n/index.js";
import { useTheme } from "../composables/theme.js";

const { t, locale, setLocale, LOCALES } = useI18n();
const { themePref, setTheme } = useTheme();
const themes = [
  ["light", Sun],
  ["dark", Moon],
  ["system", Monitor],
];
</script>

<template>
  <div class="prefs">
    <div class="lang-select" :title="t('prefs.language')">
      <Languages aria-hidden="true" />
      <select
        :aria-label="t('prefs.language')"
        :value="locale"
        @change="setLocale($event.target.value)"
      >
        <option v-for="l in LOCALES" :key="l.code" :value="l.code">
          {{ l.label }}
        </option>
      </select>
    </div>
    <div class="theme-toggle" role="radiogroup" :aria-label="t('prefs.theme')">
      <button
        v-for="[k, icon] in themes"
        :key="k"
        type="button"
        role="radio"
        :aria-checked="themePref === k"
        :class="{ on: themePref === k }"
        :title="t('prefs.' + k)"
        :aria-label="t('prefs.' + k)"
        @click="setTheme(k)"
      >
        <component :is="icon" aria-hidden="true" />
      </button>
    </div>
  </div>
</template>
