<script setup>
import { ref, computed, watch } from "vue";
import { X, Link2, Trash2, AlertTriangle, ArrowRight } from "@lucide/vue";
import { useI18n } from "../i18n/index.js";

const props = defineProps({
  open: Boolean,
  project: { type: String, required: true },
  source: { type: Object, default: null },
  initialTarget: { type: Object, default: null },
  api: { type: Function, required: true },
});
const emit = defineEmits(["close", "changed"]);

const { t } = useI18n();

const presets = ["links_to", "relates_to", "part_of", "implements", "references"];
const busy = ref(false);
const err = ref("");
const notes = ref([]);
const existing = ref([]);
const sourceChecksum = ref(null);
const filterText = ref("");
const targetPath = ref("");
const relationType = ref("links_to");
const context = ref("");
const bidirectional = ref(false);

const candidates = computed(() => {
  const srcPath = props.source?.file_path || "";
  const q = filterText.value.trim().toLowerCase();
  return notes.value.filter((n) => {
    if (n.file_path === srcPath) return false;
    if (!q) return true;
    return (
      (n.title || "").toLowerCase().includes(q) ||
      (n.file_path || "").toLowerCase().includes(q)
    );
  });
});

async function loadData() {
  if (!props.open || !props.source?.file_path) return;
  busy.value = true;
  err.value = "";
  try {
    const [allRes, relRes] = await Promise.all([
      props.api("project-notes?" + new URLSearchParams({ project: props.project })),
      props.api(
        "relations?" +
          new URLSearchParams({
            project: props.project,
            path: props.source.file_path,
          }),
      ),
    ]);
    notes.value = allRes.rows || [];
    existing.value = relRes.relations || [];
    sourceChecksum.value = relRes.checksum || null;
  } catch (e) {
    err.value = e.message;
  } finally {
    busy.value = false;
  }
}

watch(
  () => [props.open, props.source?.file_path, props.initialTarget?.file_path],
  ([isOpen]) => {
    if (!isOpen) return;
    err.value = "";
    filterText.value = "";
    relationType.value = "links_to";
    context.value = "";
    bidirectional.value = false;
    targetPath.value = props.initialTarget?.file_path || "";
    loadData();
  },
  { immediate: true },
);

async function submit() {
  if (!targetPath.value) {
    err.value = t("link.selectTarget");
    return;
  }
  busy.value = true;
  err.value = "";
  try {
    await props.api("relations", {
      project: props.project,
      source_path: props.source.file_path,
      target_path: targetPath.value,
      relation_type: relationType.value.trim(),
      context: context.value.trim() || null,
      bidirectional: bidirectional.value,
    });
    emit("changed", { action: "linked" });
    if (props.initialTarget?.file_path) {
      emit("close");
    } else {
      context.value = "";
      targetPath.value = "";
      await loadData();
    }
  } catch (e) {
    err.value = e.message;
  } finally {
    busy.value = false;
  }
}

async function removeRel(rel) {
  busy.value = true;
  err.value = "";
  try {
    await props.api("relations/delete", {
      project: props.project,
      source_path: props.source.file_path,
      relation_type: rel.relation_type,
      target: rel.target,
      checksum: sourceChecksum.value,
    });
    emit("changed", { action: "unlinked" });
    await loadData();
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
  <div class="shade" v-if="open && source" @keydown="onKey">
    <div
      class="dialog card link-dialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby="mh-link-title"
    >
      <div class="row dialog-head">
        <h2 id="mh-link-title" class="row">
          <Link2 />{{ t("link.title") }}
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

      <div class="link-endpoints">
        <div class="link-badge">
          <small>{{ t("link.source") }}</small>
          <strong>{{ source.title || source.label || source.file_path }}</strong>
          <span class="mono">{{ source.file_path }}</span>
        </div>
        <ArrowRight v-if="initialTarget" class="link-arrow" />
        <div v-if="initialTarget" class="link-badge target">
          <small>{{ t("link.target") }}</small>
          <strong>{{ initialTarget.title || initialTarget.label || initialTarget.file_path }}</strong>
          <span class="mono">{{ initialTarget.file_path }}</span>
        </div>
      </div>

      <form @submit.prevent="submit">
        <template v-if="!initialTarget">
          <label>
            {{ t("link.target") }}
            <input
              v-model="filterText"
              type="search"
              :placeholder="t('link.searchPh')"
            />
          </label>
          <select
            class="link-select"
            v-model="targetPath"
            required
            :disabled="busy || !candidates.length"
            :aria-label="t('link.target')"
          >
            <option value="" disabled>
              {{ candidates.length ? t("link.selectTarget") : t("link.noCandidates") }}
            </option>
            <option v-for="n in candidates" :key="n.file_path" :value="n.file_path">
              {{ n.title || n.file_path }} ({{ n.file_path }})
            </option>
          </select>
        </template>

        <div class="link-presets">
          <small>{{ t("link.type") }}</small>
          <div class="pills">
            <button
              v-for="p in presets"
              :key="p"
              type="button"
              class="preset-btn"
              :class="{ on: relationType === p }"
              @click="relationType = p"
            >
              {{ p }}
            </button>
          </div>
          <input
            v-model="relationType"
            required
            pattern="[a-z][a-z0-9_]{0,39}"
            :placeholder="t('link.customTypePh')"
            :aria-label="t('link.type')"
          />
        </div>

        <label>
          {{ t("link.context") }}
          <input
            v-model="context"
            maxlength="120"
            :placeholder="t('link.contextPh')"
          />
        </label>

        <label class="check-item link-bi">
          <input type="checkbox" v-model="bidirectional" />
          <span>{{ t("link.bidirectional") }}</span>
        </label>

        <div class="dialog-actions">
          <button
            class="secondary"
            type="button"
            :disabled="busy"
            @click="emit('close')"
          >
            {{ t("app.close") }}
          </button>
          <button class="primary" :disabled="busy || !targetPath">
            <Link2 />{{ t("link.submit") }}
          </button>
        </div>
      </form>

      <div v-if="err" class="err" role="alert"><AlertTriangle />{{ err }}</div>

      <div class="existing-rels">
        <small>{{ t("link.existing") }}</small>
        <div v-if="existing.length" class="rel-list">
          <div
            v-for="r in existing"
            :key="r.relation_type + ':' + r.target + ':' + r.line_index"
            class="row rel-row"
          >
            <span class="tag-quiet">{{ r.relation_type }}</span>
            <div class="rel-target">
              <strong>{{ r.target }}</strong>
              <span v-if="r.context" class="rel-context">{{ r.context }}</span>
            </div>
            <button
              class="icon danger"
              type="button"
              :title="t('link.remove')"
              :aria-label="t('link.remove')"
              :disabled="busy"
              @click="removeRel(r)"
            >
              <Trash2 />
            </button>
          </div>
        </div>
        <p v-else class="rel-empty">{{ t("link.noExisting") }}</p>
      </div>
    </div>
  </div>
</template>
