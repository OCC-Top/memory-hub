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
    <div class="login-shell">
      <form class="card login-card" @submit.prevent="emit('login')">
        <div class="brand"><Layers />Memory Hub</div>
        <h1>{{ t("login.heading") }}</h1>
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

      <div class="login-visual" aria-hidden="true">
        <svg class="constellation-svg" viewBox="0 0 420 320" fill="none">
          <defs>
            <linearGradient id="mh-constellation-grad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#2563eb" />
              <stop offset="55%" stop-color="#5b50ec" />
              <stop offset="100%" stop-color="#8b5cf6" />
            </linearGradient>
          </defs>
          <g class="c-grid">
            <line x1="0" y1="64" x2="420" y2="64" />
            <line x1="0" y1="128" x2="420" y2="128" />
            <line x1="0" y1="192" x2="420" y2="192" />
            <line x1="0" y1="256" x2="420" y2="256" />
            <line x1="70" y1="0" x2="70" y2="320" />
            <line x1="140" y1="0" x2="140" y2="320" />
            <line x1="210" y1="0" x2="210" y2="320" />
            <line x1="280" y1="0" x2="280" y2="320" />
            <line x1="350" y1="0" x2="350" y2="320" />
          </g>

          <g>
            <line class="c-edge-accent" x1="210" y1="156" x2="126" y2="104" />
            <line class="c-edge-accent" x1="210" y1="156" x2="296" y2="108" />
            <line class="c-edge" x1="210" y1="156" x2="144" y2="226" />
            <line class="c-edge" x1="210" y1="156" x2="306" y2="218" />
            <line class="c-edge-dash" x1="126" y1="104" x2="74" y2="152" />
            <line class="c-edge-dash" x1="296" y1="108" x2="352" y2="74" />
            <line class="c-edge" x1="144" y1="226" x2="246" y2="262" />
          </g>

          <circle class="c-ring" cx="210" cy="156" r="24" />
          <circle class="c-ring" cx="210" cy="156" r="44" />

          <circle class="c-node-accent" cx="210" cy="156" r="7" />
          <circle class="c-node" cx="126" cy="104" r="5" />
          <circle class="c-node" cx="296" cy="108" r="5" />
          <circle class="c-node" cx="144" cy="226" r="4.5" />
          <circle class="c-node" cx="306" cy="218" r="4.5" />
          <circle class="c-node-dim" cx="74" cy="152" r="3.5" />
          <circle class="c-node-dim" cx="352" cy="74" r="3.5" />
          <circle class="c-node-dim" cx="246" cy="262" r="3.5" />

          <text class="c-tick-accent" x="224" y="152">index</text>
          <text class="c-tick" x="76" y="96">[[notes]]</text>
          <text class="c-tick" x="278" y="94">MCP / Bearer</text>
          <text class="c-tick" x="292" y="236">1024d</text>
          <text class="c-tick" x="108" y="248">relates_to</text>
        </svg>
      </div>
    </div>
  </div>
</template>
