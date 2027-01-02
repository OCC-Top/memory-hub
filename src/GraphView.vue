<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from "vue";
import cytoscape from "cytoscape";
import { RefreshCw, ExternalLink, GitBranch, AlertTriangle } from "@lucide/vue";
import { useI18n } from "./i18n/index.js";
import { useTheme } from "./composables/theme.js";

const props = defineProps({
  project: { type: String, required: true },
  api: { type: Function, required: true },
});
const emit = defineEmits(["open-note"]);

const { t } = useI18n();
const { resolvedTheme } = useTheme();

const container = ref(null);
const loading = ref(false);
const err = ref("");
const limit = ref(60);
const filter = ref("all");
const stats = ref(null);
const selected = ref(null);
const loadedCount = ref(0);

const filterKeys = ["all", "bidirectional", "isolated", "broken"];

let cy = null;
let loadedNodes = new Map();
let loadedEdges = new Map();

function cyStyle(isDark) {
  if (isDark) {
    return [
      {
        selector: "node",
        style: {
          label: "data(label)",
          "font-size": 11,
          color: "#e6edf2",
          "text-valign": "bottom",
          "text-margin-y": 6,
          "background-color": "#22c3e6",
          "border-color": "#6be2f8",
          "border-width": 1.5,
          width: 22,
          height: 22,
          "text-max-width": 120,
          "text-wrap": "ellipsis",
        },
      },
      {
        selector: 'node[kind = "isolated"]',
        style: {
          "background-color": "#2b210e",
          "border-color": "#f0b248",
          "border-width": 2,
          color: "#e6edf2",
        },
      },
      {
        selector: 'node[kind = "broken"]',
        style: {
          shape: "diamond",
          "background-color": "#2c1416",
          "border-color": "#f26c67",
          "border-width": 2,
          "border-style": "dashed",
          color: "#f58b87",
        },
      },
      {
        selector: "node:selected",
        style: {
          "border-color": "#8ceeff",
          "border-width": 3,
          "overlay-color": "#22c3e6",
          "overlay-opacity": 0.22,
          "overlay-padding": 5,
        },
      },
      {
        selector: "edge",
        style: {
          width: 1.5,
          "line-color": "#3d525c",
          "target-arrow-color": "#3d525c",
          "target-arrow-shape": "triangle",
          "curve-style": "bezier",
          "arrow-scale": 0.85,
        },
      },
      {
        selector: "edge[?bidirectional]",
        style: {
          width: 2.5,
          "line-color": "#22c3e6",
          "target-arrow-color": "#22c3e6",
          "source-arrow-color": "#22c3e6",
          "source-arrow-shape": "triangle",
        },
      },
      {
        selector: "edge[?broken]",
        style: {
          "line-style": "dashed",
          "line-color": "#e0625d",
          "target-arrow-color": "#e0625d",
        },
      },
    ];
  }
  return [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "font-size": 11,
        color: "#162024",
        "text-valign": "bottom",
        "text-margin-y": 6,
        "background-color": "#0d9ab8",
        "border-color": "#087c96",
        "border-width": 1.5,
        width: 22,
        height: 22,
        "text-max-width": 120,
        "text-wrap": "ellipsis",
      },
    },
    {
      selector: 'node[kind = "isolated"]',
      style: {
        "background-color": "#fdf1d6",
        "border-color": "#b87414",
        "border-width": 2,
      },
    },
    {
      selector: 'node[kind = "broken"]',
      style: {
        shape: "diamond",
        "background-color": "#fdeceb",
        "border-color": "#c43b37",
        "border-width": 2,
        "border-style": "dashed",
        color: "#b4322e",
      },
    },
    {
      selector: "node:selected",
      style: {
        "border-color": "#065e73",
        "border-width": 3,
        "overlay-color": "#1fb6d5",
        "overlay-opacity": 0.16,
        "overlay-padding": 5,
      },
    },
    {
      selector: "edge",
      style: {
        width: 1.5,
        "line-color": "#95aeb7",
        "target-arrow-color": "#95aeb7",
        "target-arrow-shape": "triangle",
        "curve-style": "bezier",
        "arrow-scale": 0.85,
      },
    },
    {
      selector: "edge[?bidirectional]",
      style: {
        width: 2.5,
        "line-color": "#0d9ab8",
        "target-arrow-color": "#0d9ab8",
        "source-arrow-color": "#0d9ab8",
        "source-arrow-shape": "triangle",
      },
    },
    {
      selector: "edge[?broken]",
      style: {
        "line-style": "dashed",
        "line-color": "#d45550",
        "target-arrow-color": "#d45550",
      },
    },
  ];
}

function buildElements() {
  const nodes = Array.from(loadedNodes.values());
  const edges = Array.from(loadedEdges.values());
  const keepNodeIds = new Set();

  if (filter.value === "all") {
    nodes.forEach((n) => keepNodeIds.add(n.id));
  } else if (filter.value === "isolated") {
    nodes
      .filter((n) => n.kind === "isolated")
      .forEach((n) => keepNodeIds.add(n.id));
  } else if (filter.value === "broken") {
    edges
      .filter((e) => e.broken)
      .forEach((e) => {
        keepNodeIds.add(e.source);
        keepNodeIds.add(e.target);
      });
  } else if (filter.value === "bidirectional") {
    edges
      .filter((e) => e.bidirectional)
      .forEach((e) => {
        keepNodeIds.add(e.source);
        keepNodeIds.add(e.target);
      });
  }

  const els = [];
  for (const n of nodes) {
    if (!keepNodeIds.has(n.id)) continue;
    els.push({ data: { ...n } });
  }
  for (const e of edges) {
    if (!keepNodeIds.has(e.source) || !keepNodeIds.has(e.target)) continue;
    if (filter.value === "bidirectional" && !e.bidirectional) continue;
    if (filter.value === "broken" && !e.broken) continue;
    els.push({ data: { ...e } });
  }
  return els;
}

function renderCy() {
  if (!container.value) return;
  if (cy) {
    cy.destroy();
    cy = null;
  }
  cy = cytoscape({
    container: container.value,
    elements: buildElements(),
    style: cyStyle(resolvedTheme.value === "dark"),
    layout: {
      name: "cose",
      animate: false,
      nodeRepulsion: 6000,
      idealEdgeLength: 90,
      padding: 24,
    },
  });
  cy.on("tap", "node", (evt) => {
    selected.value = evt.target.data();
  });
  cy.on("tap", (evt) => {
    if (evt.target === cy) selected.value = null;
  });
}

async function load(centerId = null) {
  loading.value = true;
  err.value = "";
  try {
    const params = { project: props.project, limit: limit.value };
    if (centerId != null) params.center = centerId;
    const res = await props.api("graph?" + new URLSearchParams(params));
    stats.value = res.stats;
    if (centerId == null) {
      loadedNodes = new Map();
      loadedEdges = new Map();
      selected.value = null;
    }
    for (const n of res.nodes) {
      if (loadedNodes.size < 200 || loadedNodes.has(n.id)) {
        loadedNodes.set(n.id, n);
      }
    }
    loadedCount.value = loadedNodes.size;
    for (const e of res.edges) {
      if (loadedNodes.has(e.source) && loadedNodes.has(e.target)) {
        loadedEdges.set(e.id, e);
      }
    }
    renderCy();
  } catch (e) {
    err.value = e.message;
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.project,
  () => load(null),
);
watch(filter, () => renderCy());
watch(limit, () => load(null));
watch(resolvedTheme, () => {
  if (cy) cy.style(cyStyle(resolvedTheme.value === "dark")).update();
});
onMounted(() => load(null));
onBeforeUnmount(() => {
  if (cy) cy.destroy();
});
</script>

<template>
  <div class="graph-wrap">
    <div class="row graph-bar card">
      <div class="row filter-group" role="group" :aria-label="t('graph.filters')">
        <button
          v-for="k in filterKeys"
          :key="k"
          type="button"
          :class="{ selected: filter === k }"
          :aria-pressed="filter === k"
          @click="filter = k"
        >
          {{ t("graph." + k) }}
        </button>
      </div>
      <div class="spacer"></div>
      <label class="inline-label">
        {{ t("graph.limit") }}
        <select
          v-model.number="limit"
          :aria-label="t('graph.limit')"
          :disabled="loading"
        >
          <option :value="30">30</option>
          <option :value="60">60</option>
          <option :value="120">120</option>
          <option :value="200">200</option>
        </select>
      </label>
      <button class="secondary" type="button" @click="load(null)" :disabled="loading">
        <RefreshCw :class="{ spin: loading }" />{{ t("graph.reset") }}
      </button>
    </div>

    <div v-if="stats" class="row graph-meta">
      <span class="pill">{{ t("graph.notes", { n: stats.total_notes }) }}</span>
      <span class="pill">{{ t("graph.loaded", { n: loadedCount }) }}</span>
      <span class="pill">{{ t("graph.bi", { n: stats.bidirectional_pairs }) }}</span>
      <span class="pill warn">{{ t("graph.iso", { n: stats.isolated_notes }) }}</span>
      <span class="pill bad">{{ t("graph.brk", { n: stats.broken_links }) }}</span>
      <span v-if="stats.truncated" class="pill warn">
        {{ t("graph.truncated") }}
      </span>
    </div>

    <div v-if="err" class="err row" role="alert">
      <AlertTriangle />{{ err }}
    </div>

    <div class="card graph-stage">
      <div ref="container" class="cy-canvas"></div>
      <div v-if="selected" class="row graph-detail">
        <div class="graph-detail-info">
          <strong>{{ selected.label }}</strong>
          <p v-if="selected.file_path">
            {{ t("graph.degree", { path: selected.file_path, n: selected.degree }) }}
          </p>
          <p v-else>{{ t("graph.brokenTarget") }}</p>
        </div>
        <div class="spacer"></div>
        <button
          v-if="selected.entity_id != null"
          class="secondary"
          type="button"
          @click="load(selected.entity_id)"
          :disabled="loading"
        >
          <GitBranch />{{ t("graph.expand") }}
        </button>
        <button
          v-if="selected.file_path"
          class="primary"
          type="button"
          @click="emit('open-note', selected.file_path)"
        >
          <ExternalLink />{{ t("graph.open") }}
        </button>
      </div>
    </div>
  </div>
</template>
