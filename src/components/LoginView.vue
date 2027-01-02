<script setup>
import { ref, computed } from "vue";
import { Layers, LockKeyhole, CircleHelp } from "@lucide/vue";
import PrefSwitcher from "./PrefSwitcher.vue";
import { useI18n } from "../i18n/index.js";

defineProps({
  busy: Boolean,
  error: { type: String, default: "" },
});
const emit = defineEmits(["login"]);
const password = defineModel({ type: String, default: "" });
const { t } = useI18n();

// Tooltip is visible on hover, keyboard focus, or tap (pinned); Escape dismisses.
const hovered = ref(false),
  focused = ref(false),
  pinned = ref(false),
  dismissed = ref(false);
const hintOpen = computed(
  () => !dismissed.value && (hovered.value || focused.value || pinned.value),
);
function onEnter() {
  dismissed.value = false;
  hovered.value = true;
}
function onFocus() {
  dismissed.value = false;
  focused.value = true;
}
function onBlur() {
  focused.value = false;
  pinned.value = false;
}
function toggle() {
  dismissed.value = false;
  pinned.value = !pinned.value;
}
function hide() {
  pinned.value = false;
  dismissed.value = true;
}
</script>

<template>
  <div class="login">
    <div class="login-prefs"><PrefSwitcher /></div>
    <form class="card login-card" @submit.prevent="emit('login')">
      <div class="brand"><Layers />Memory Hub</div>
      <h1>{{ t("login.heading") }}</h1>
      <p class="login-sub">{{ t("login.sub") }}</p>
      <label class="field-label" for="mh-password">{{ t("login.password") }}</label>
      <div class="pw-field">
        <input
          id="mh-password"
          v-model="password"
          type="password"
          autocomplete="current-password"
          :placeholder="t('login.placeholder')"
          aria-describedby="mh-pw-hint"
          required
        />
        <span
          class="hint-wrap"
          @mouseenter="onEnter"
          @mouseleave="hovered = false"
          @keydown.esc.stop="hide"
        >
          <button
            type="button"
            class="hint-btn"
            :aria-label="t('login.hintLabel')"
            aria-describedby="mh-pw-hint"
            :aria-expanded="hintOpen"
            @click="toggle"
            @focus="onFocus"
            @blur="onBlur"
          >
            <CircleHelp aria-hidden="true" />
          </button>
          <span
            id="mh-pw-hint"
            role="tooltip"
            class="tooltip"
            :class="{ open: hintOpen }"
          >
            <span>{{ t("login.hint") }}</span>
            <code class="hint-cmd">{{ t("login.hintCmd") }}</code>
          </span>
        </span>
      </div>
      <button class="primary block" :disabled="busy">
        <LockKeyhole />{{ busy ? t("login.connecting") : t("login.submit") }}
      </button>
      <p class="err" v-if="error" role="alert">{{ error }}</p>
    </form>
  </div>
</template>
