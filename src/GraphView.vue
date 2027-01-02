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
let hoveredId = null;
let declutterRaf = 0;
let lastFontZoom = -1;

function cyStyle(isDark, fontSize = 10.5, maxW = 100) {
  const palette = isDark
    ? {
        canvas: "#0c0f12",
        dot: "#38d6f5",
        dotBorder: "#b5f4ff",
        dotGlow: "#22c3e6",
        dotGlowOpacity: 0.32,
        iso: "#f0b248",
        isoBorder: "#fde3ad",
        isoGlow: "#f0b248",
        brk: "#f26c67",
        brkBg: "#2c1416",
        brkGlow: "#f26c67",
        label: "#dce6ed",
        labelFocus: "#ffffff",
        brkLabel: "#f59894",
        edge: "#4a6370",
        edgeBi: "#22c3e6",
        edgeBrk: "#e0625d",
      }
    : {
        canvas: "#f9f7f2",
        dot: "#0ea5c6",
        dotBorder: "#dff7fc",
        dotGlow: "#1fb6d5",
        dotGlowOpacity: 0.24,
        iso: "#c88622",
        isoBorder: "#fef4dc",
        isoGlow: "#d99a36",
        brk: "#c43b37",
        brkBg: "#fdeceb",
        brkGlow: "#d45550",
        label: "#26363d",
        labelFocus: "#0c181d",
        brkLabel: "#b4322e",
        edge: "#9ab0b8",
        edgeBi: "#0d9ab8",
        edgeBrk: "#d45550",
      };

  return [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "font-size": fontSize,
        "font-weight": 500,
        color: palette.label,
        "text-valign": "bottom",
        "text-halign": "center",
        "text-margin-y": 6,
        "text-max-width": maxW,
        "text-wrap": "ellipsis",
        "text-opacity": 0.86,
        "text-background-color": palette.canvas,
        "text-background-opacity": 0.72,
        "text-background-padding": 2,
        "text-background-shape": "roundrectangle",
        "background-color": palette.dot,
        "border-color": palette.dotBorder,
        "border-width": 1.2,
        width: "mapData(degree, 0, 10, 7, 13)",
        height: "mapData(degree, 0, 10, 7, 13)",
        "underlay-color": palette.dotGlow,
        "underlay-padding": 5,
        "underlay-opacity": palette.dotGlowOpacity,
        "underlay-shape": "ellipse",
        "transition-property": "opacity, text-opacity, underlay-padding, underlay-opacity",
        "transition-duration": 140,
      },
    },
    {
      selector: 'node[kind = "isolated"]',
      style: {
        width: 6.5,
        height: 6.5,
        "background-color": palette.iso,
        "border-color": palette.isoBorder,
        "border-width": 1,
        "underlay-color": palette.isoGlow,
        "underlay-padding": 4,
        "underlay-opacity": isDark ? 0.24 : 0.2,
      },
    },
    {
      selector: 'node[kind = "broken"]',
      style: {
        shape: "diamond",
        width: 8,
        height: 8,
        "background-color": palette.brkBg,
        "border-color": palette.brk,
        "border-width": 1.5,
        "border-style": "dashed",
        "underlay-color": palette.brkGlow,
        "underlay-padding": 4,
        "underlay-opacity": 0.2,
        color: palette.brkLabel,
      },
    },
    {
      selector: "edge",
      style: {
        width: 0.9,
        opacity: 0.48,
        "line-color": palette.edge,
        "target-arrow-color": palette.edge,
        "target-arrow-shape": "triangle",
        "curve-style": "bezier",
        "arrow-scale": 0.55,
        "transition-property": "opacity, width",
        "transition-duration": 140,
      },
    },
    {
      selector: "edge[?bidirectional]",
      style: {
        width: 1.5,
        opacity: 0.78,
        "line-color": palette.edgeBi,
        "target-arrow-color": palette.edgeBi,
        "source-arrow-color": palette.edgeBi,
        "source-arrow-shape": "triangle",
      },
    },
    {
      selector: "edge[?broken]",
      style: {
        "line-style": "dashed",
        opacity: 0.58,
        "line-color": palette.edgeBrk,
        "target-arrow-color": palette.edgeBrk,
      },
    },
    {
      selector: "node.label-hidden",
      style: {
        "text-opacity": 0,
        "text-background-opacity": 0,
      },
    },
    {
      selector: ".dimmed",
      style: {
        opacity: 0.2,
      },
    },
    {
      selector: "node.neighbor",
      style: {
        opacity: 1,
        "underlay-padding": 6.5,
        "underlay-opacity": isDark ? 0.42 : 0.3,
        "text-opacity": 0.96,
      },
    },
    {
      selector: "edge.neighbor",
      style: {
        opacity: 0.92,
        width: 1.4,
      },
    },
    {
      selector: "node.focused, node:selected",
      style: {
        opacity: 1,
        "underlay-padding": 9,
        "underlay-opacity": isDark ? 0.52 : 0.38,
        "border-width": 2,
        color: palette.labelFocus,
        "font-weight": 600,
        "text-opacity": 1,
        "text-background-opacity": 0.92,
        "text-max-width": 220,
        "z-index": 999,
      },
    },
  ];
}

function getActiveFocusNode() {
  if (!cy) return null;
  if (hoveredId) {
    const n = cy.getElementById(hoveredId);
    if (n && n.length) return n;
  }
  if (selected.value) {
    const n = cy.getElementById(selected.value.id);
    if (n && n.length) return n;
  }
  return null;
}

function applyFocusHighlight() {
  if (!cy) return;
  const focus = getActiveFocusNode();
  cy.batch(() => {
    cy.elements().removeClass("dimmed neighbor focused");
    if (!focus) return;
    const hood = focus.closedNeighborhood();
    cy.elements().difference(hood).addClass("dimmed");
    hood.addClass("neighbor");
    focus.addClass("focused");
  });
}

function updateAdaptiveLabels(forceFont = false) {
  declutterRaf = 0;
  if (!cy) return;
  const z = cy.zoom();
  const fontSize = Math.max(
    8.5,
    Math.min(11.5, 10.5 / Math.pow(Math.max(z, 0.35), 0.35)),
  );
  const maxW = z < 0.7 ? 74 : z < 1.2 ? 104 : 150;
  const renderedFont = fontSize * z;

  if (forceFont || Math.abs(z - lastFontZoom) > 0.06) {
    lastFontZoom = z;
    cy.style(cyStyle(resolvedTheme.value === "dark", fontSize, maxW)).update();
  }

  const focus = getActiveFocusNode();
  const focusHood = focus ? focus.closedNeighborhood("node") : null;

  const nodes = cy
    .nodes()
    .toArray()
    .sort((a, b) => {
      const pa =
        (focus && a.id() === focus.id() ? 1000 : 0) +
        (focusHood && focusHood.contains(a) ? 200 : 0) +
        (a.data("degree") || 0) * 10;
      const pb =
        (focus && b.id() === focus.id() ? 1000 : 0) +
        (focusHood && focusHood.contains(b) ? 200 : 0) +
        (b.data("degree") || 0) * 10;
      return pb - pa;
    });

  const placed = [];
  const padX = 10;
  const padY = 5;

  cy.batch(() => {
    for (const node of nodes) {
      const isFocused = Boolean(focus && node.id() === focus.id());
      const isNeighbor = Boolean(focusHood && focusHood.contains(node));

      if (
        z < 0.45 &&
        !isFocused &&
        !isNeighbor &&
        (node.data("degree") || 0) < 2
      ) {
        node.addClass("label-hidden");
        continue;
      }

      const pos = node.renderedPosition();
      const r = (node.renderedOuterHeight() || 8) / 2;
      const label = String(node.data("label") || "");
      let units = 0;
      for (const ch of label) units += ch.charCodeAt(0) > 255 ? 1.05 : 0.6;
      const estW = Math.min(maxW * z, Math.max(22, units * renderedFont));
      const boxW = estW + padX;
      const boxH = renderedFont * 1.45 + padY;
      const top = pos.y + r + 3;
      const box = {
        x1: pos.x - boxW / 2,
        x2: pos.x + boxW / 2,
        y1: top,
        y2: top + boxH,
      };

      const collides =
        !isFocused &&
        placed.some(
          (b) =>
            !(
              box.x2 < b.x1 ||
              box.x1 > b.x2 ||
              box.y2 < b.y1 ||
              box.y1 > b.y2
            ),
        );

      if (collides) {
        node.addClass("label-hidden");
      } else {
        node.removeClass("label-hidden");
        placed.push(box);
      }
    }
  });
}

function scheduleDeclutter(forceFont = false) {
  if (declutterRaf) cancelAnimationFrame(declutterRaf);
  declutterRaf = requestAnimationFrame(() => updateAdaptiveLabels(forceFont));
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
  hoveredId = null;
  lastFontZoom = -1;

  cy = cytoscape({
    container: container.value,
    elements: buildElements(),
    style: cyStyle(resolvedTheme.value === "dark"),
    minZoom: 0.25,
    maxZoom: 4,
    wheelSensitivity: 0.25,
    layout: {
      name: "cose",
      animate: false,
      nodeDimensionsIncludeLabels: true,
      nodeRepulsion: () => 18000,
      idealEdgeLength: () => 125,
      nodeOverlap: 28,
      componentSpacing: 76,
      gravity: 0.16,
      padding: 44,
    },
  });

  cy.on("tap", "node", (evt) => {
    selected.value = evt.target.data();
    applyFocusHighlight();
    scheduleDeclutter();
  });
  cy.on("tap", (evt) => {
    if (evt.target === cy) {
      selected.value = null;
      applyFocusHighlight();
      scheduleDeclutter();
    }
  });
  cy.on("mouseover", "node", (evt) => {
    hoveredId = evt.target.id();
    container.value.style.cursor = "pointer";
    applyFocusHighlight();
    scheduleDeclutter();
  });
  cy.on("mouseout", "node", () => {
    hoveredId = null;
    if (container.value) container.value.style.cursor = "";
    applyFocusHighlight();
    scheduleDeclutter();
  });
  cy.on("zoom pan resize", () => scheduleDeclutter());
  cy.on("layoutstop", () => {
    applyFocusHighlight();
    scheduleDeclutter(true);
  });

  // Fallback declutter in case synchronous cose already finished before listener
  applyFocusHighlight();
  scheduleDeclutter(true);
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
  if (cy) {
    cy.style(cyStyle(resolvedTheme.value === "dark")).update();
    lastFontZoom = -1;
    scheduleDeclutter(true);
  }
});
onMounted(() => load(null));
onBeforeUnmount(() => {
  if (declutterRaf) cancelAnimationFrame(declutterRaf);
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
