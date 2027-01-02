<script setup>
import { ref, computed, watch } from "vue";
import { X, SlidersHorizontal, Check, Copy, AlertTriangle, Cpu } from "@lucide/vue";
import { useI18n } from "../i18n/index.js";

const props = defineProps({
  open: Boolean,
  settings: { type: Object, required: true },
  api: { type: Function, required: true },
});
const emit = defineEmits(["close", "saved", "copy"]);

const { t, te } = useI18n();

const busy = ref(false);
const err = ref("");
const minSim = ref(0.38);
const selectedModel = ref("");

const models = computed(() => props.settings?.models || []);
const activeModel = computed(() => props.settings?.active_model || null);
const currentModelObj = computed(() =>
  models.value.find((m) => m.model === selectedModel.value) || models.value[0] || null,
);
const modelChanged = computed(
  () => Boolean(selectedModel.value && selectedModel.value !== activeModel.value),
);
const previewCmd = computed(
  () =>
    `python3 scripts/switch_model.py --model ${selectedModel.value || activeModel.value || "minilm-l12"} --min-similarity ${Number(minSim.value).toFixed(2)}`,
);

watch(
  () => [props.open, props.settings],
  ([isOpen]) => {
    if (!isOpen) return;
    err.value = "";
    minSim.value = Number(props.settings?.min_similarity ?? 0.38);
    selectedModel.value =
      props.settings?.preferred_model ||
      props.settings?.active_model ||
      models.value[0]?.model ||
      "";
  },
  { immediate: true },
);

function applyRecommended() {
  if (!currentModelObj.value) return;
  minSim.value = currentModelObj.value.recommended_min_similarity;
}

async function save() {
  busy.value = true;
  err.value = "";
  try {
    const updated = await props.api("search/settings", {
      min_similarity: Number(minSim.value),
      preferred_model: selectedModel.value || undefined,
    });
    emit("saved", updated);
    emit("close");
  } catch (e) {
    err.value = e.message;
  } finally {
    busy.value = false;
  }
}

function onKey(e) {
  if (e.key === "Escape" && !busy.value) emit("close");
}
</script>

<template>
  <div class="shade" v-if="open" @keydown="onKey">
    <div
      class="dialog card search-settings-dialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby="mh-search-settings-title"
    >
      <div class="row dialog-head">
        <h2 id="mh-search-settings-title" class="row">
          <SlidersHorizontal />{{ t("searchSettings.title") }}
        </h2>
        <div class="spacer"></div>
        <button
          class="icon"
          type="button"
          :title="t('app.close')"
          :aria-label="t('app.close')"
          :disabled="busy"
          @click="emit('close')"
        >
          <X />
        </button>
      </div>

      <form @submit.prevent="save">
        <div class="sim-section">
          <div class="row sim-head">
            <label class="inline" for="mh-min-sim">{{
              t("searchSettings.threshold")
            }}</label>
            <button
              v-if="currentModelObj"
              class="chip-btn"
              type="button"
              @click="applyRecommended"
            >
              {{
                t("searchSettings.useRecommended", {
                  sim: currentModelObj.recommended_min_similarity.toFixed(2),
                })
              }}
            </button>
          </div>
          <div class="row sim-row">
            <input
              type="range"
              min="0.05"
              max="0.95"
              step="0.01"
              v-model.number="minSim"
              :aria-label="t('searchSettings.threshold')"
            />
            <input
              id="mh-min-sim"
              class="sim-num num"
              type="number"
              min="0.05"
              max="0.95"
              step="0.01"
              required
              v-model.number="minSim"
            />
          </div>
          <p class="sim-hint">{{ t("searchSettings.thresholdHint") }}</p>
        </div>

        <div class="model-section">
          <div class="model-head">
            <strong>{{ t("searchSettings.modelTitle") }}</strong>
            <p class="sim-hint">{{ t("searchSettings.modelHint") }}</p>
          </div>
          <div class="model-cards" role="radiogroup" :aria-label="t('searchSettings.modelTitle')">
            <button
              v-for="m in models"
              :key="m.id"
              type="button"
              role="radio"
              class="model-card"
              :class="{ on: selectedModel === m.model }"
              :aria-checked="selectedModel === m.model"
              @click="selectedModel = m.model"
            >
              <div class="row model-card-top">
                <Cpu class="model-ico" />
                <strong>{{ m.label }}</strong>
                <div class="spacer"></div>
                <span v-if="activeModel === m.model" class="pill">{{
                  t("searchSettings.activeBadge")
                }}</span>
                <span v-else-if="selectedModel === m.model" class="pill warn">{{
                  t("searchSettings.selectedBadge")
                }}</span>
              </div>
              <p class="model-desc">{{ te("searchSettings.desc." + m.id, "") }}</p>
              <div class="row model-meta">
                <span>{{ t("searchSettings.dims", { n: m.dimensions }) }}</span>
                <span>{{ t("searchSettings.ram", { ram: m.ram_hint }) }}</span>
                <span>{{ t("searchSettings.disk", { mb: m.disk_mb }) }}</span>
                <span>{{
                  t("searchSettings.recSim", {
                    sim: m.recommended_min_similarity.toFixed(2),
                  })
                }}</span>
              </div>
            </button>
          </div>
        </div>

        <div v-if="modelChanged" class="cmd-box">
          <strong>{{ t("searchSettings.applyCmdTitle") }}</strong>
          <p class="sim-hint">{{ t("searchSettings.applyCmdHint") }}</p>
          <div class="row cmd-line">
            <code class="mono">{{ previewCmd }}</code>
            <button
              class="icon secondary"
              type="button"
              :title="t('tokens.copy')"
              :aria-label="t('tokens.copy')"
              @click="emit('copy', previewCmd)"
            >
              <Copy />
            </button>
          </div>
        </div>

        <div class="dialog-actions">
          <button
            class="secondary"
            type="button"
            :disabled="busy"
            @click="emit('close')"
          >
            {{ t("app.close") }}
          </button>
          <button class="primary" :disabled="busy">
            <Check />{{ t("searchSettings.save") }}
          </button>
        </div>
      </form>

      <div v-if="err" class="err" role="alert"><AlertTriangle />{{ err }}</div>
    </div>
  </div>
</template>
