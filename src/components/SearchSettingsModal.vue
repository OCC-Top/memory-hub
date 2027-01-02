<script setup>
import { ref, computed, watch } from "vue";
import { X, SlidersHorizontal, Check, AlertTriangle, Cpu } from "@lucide/vue";
import { useI18n } from "../i18n/index.js";

const props = defineProps({
  open: Boolean,
  settings: { type: Object, required: true },
  api: { type: Function, required: true },
});
const emit = defineEmits(["close", "saved"]);

const { t, te } = useI18n();

const busy = ref(false);
const err = ref("");
const minSim = ref(0.38);

const models = computed(() => props.settings?.models || []);
const activeModelName = computed(() => props.settings?.active_model || null);
const activeModelObj = computed(
  () =>
    models.value.find((m) => m.model === activeModelName.value) ||
    models.value[0] ||
    null,
);

watch(
  () => [props.open, props.settings],
  ([isOpen]) => {
    if (!isOpen) return;
    err.value = "";
    minSim.value = Number(props.settings?.min_similarity ?? 0.38);
  },
  { immediate: true },
);

function applyRecommended() {
  if (!activeModelObj.value) return;
  minSim.value = activeModelObj.value.recommended_min_similarity;
}

async function save() {
  busy.value = true;
  err.value = "";
  try {
    const updated = await props.api("search/settings", {
      min_similarity: Number(minSim.value),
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
        <div class="model-section" v-if="activeModelObj">
          <div class="model-head">
            <strong>{{ t("searchSettings.modelTitle") }}</strong>
          </div>
          <div class="model-card on active-readonly">
            <div class="row model-card-top">
              <Cpu class="model-ico" />
              <strong>{{ activeModelObj.label }}</strong>
              <div class="spacer"></div>
              <span class="pill">{{ t("searchSettings.activeBadge") }}</span>
            </div>
            <p class="model-desc">{{ te("searchSettings.desc." + activeModelObj.id, "") }}</p>
            <div class="row model-meta">
              <span>{{ t("searchSettings.dims", { n: settings.active_dimensions || activeModelObj.dimensions }) }}</span>
              <span>{{ t("searchSettings.ram", { ram: activeModelObj.ram_hint }) }}</span>
              <span>{{ t("searchSettings.disk", { mb: activeModelObj.disk_mb }) }}</span>
              <span>{{
                t("searchSettings.recSim", {
                  sim: activeModelObj.recommended_min_similarity.toFixed(2),
                })
              }}</span>
            </div>
          </div>
          <p class="sim-hint">{{ t("searchSettings.modelInstallHint") }}</p>
        </div>

        <div class="sim-section">
          <div class="row sim-head">
            <label class="inline" for="mh-min-sim">{{
              t("searchSettings.threshold")
            }}</label>
            <button
              v-if="activeModelObj"
              class="chip-btn"
              type="button"
              @click="applyRecommended"
            >
              {{
                t("searchSettings.useRecommended", {
                  sim: activeModelObj.recommended_min_similarity.toFixed(2),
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
