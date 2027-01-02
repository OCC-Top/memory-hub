<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount } from "vue";
import cytoscape from "cytoscape";
import {
  RefreshCw,
  ExternalLink,
  GitBranch,
  AlertTriangle,
  Link2,
  Trash2,
  X,
} from "@lucide/vue";
import { useI18n } from "./i18n/index.js";
import { useTheme } from "./composables/theme.js";

const props = defineProps({
  project: { type: String, required: true },
  api: { type: Function, required: true },
  refreshToken: { type: Number, default: 0 },
});
const emit = defineEmits(["open-note", "link-notes", "unlink-edge"]);

const { t } = useI18n();
const { resolvedTheme } = useTheme();

const stageWrap = ref(null);
const container = ref(null);
const loading = ref(false);
const err = ref("");
const limit = ref(60);
const filter = ref("all");
const stats = ref(null);
const selected = ref(null);
const loadedCount = ref(0);

// Interactive linking state
const connectMode = ref(false);
const pickingSource = ref(null); // node data when started via right-click "Connect from here"
const dragState = ref(null); // { source, x1, y1, x2, y2, hoverTarget }
const ctxMenu = ref(null); // { kind: 'node'|'edge', x, y, data }

const filterKeys = ["all", "bidirectional", "isolated", "broken"];

const isLinkingActive = computed(() => connectMode.value || Boolean(pickingSource.value));

let cy = null;
let loadedNodes = new Map();
let loadedEdges = new Map();
let hoveredId = null;
let declutterRaf = 0;
let lastFontZoom = -1;
let activeDragNode = null;
let shiftGrabbedNode = null;

function cyStyle(isDark, fontSize = 10.5, maxW = 100) {
  const palette = isDark
    ? {
        canvas: "#090b12",
        dot: "#6384ff",
        dotBorder: "#c7d2fe",
        dotGlow: "#6366f1",
        dotGlowOpacity: 0.34,
        iso: "#eab308",
        isoBorder: "#fef08a",
        isoGlow: "#eab308",
        brk: "#e5484d",
        brkBg: "#2c1418",
        brkGlow: "#e5484d",
        label: "#dde2ee",
        labelFocus: "#ffffff",
        brkLabel: "#f59894",
        edge: "#47516b",
        edgeBi: "#8b5cf6",
        edgeBrk: "#e5484d",
      }
    : {
        canvas: "#f8f9fc",
        dot: "#3b5bdb",
        dotBorder: "#e0e7ff",
        dotGlow: "#6366f1",
        dotGlowOpacity: 0.24,
        iso: "#ca8a04",
        isoBorder: "#fef9c3",
        isoGlow: "#eab308",
        brk: "#dc2626",
        brkBg: "#feecec",
        brkGlow: "#dc2626",
        label: "#1f2937",
        labelFocus: "#0b0d14",
        brkLabel: "#b91c1c",
        edge: "#98a2b8",
        edgeBi: "#7c3aed",
        edgeBrk: "#dc2626",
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
        "transition-property":
          "opacity, text-opacity, underlay-padding, underlay-opacity",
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

function closeContextMenu() {
  ctxMenu.value = null;
}

function cancelLinking() {
  pickingSource.value = null;
  dragState.value = null;
  activeDragNode = null;
  if (shiftGrabbedNode) {
    shiftGrabbedNode.grabify();
    shiftGrabbedNode = null;
  }
  connectMode.value = false;
  if (cy) cy.autoungrabify(false);
}

function toggleConnectMode() {
  closeContextMenu();
  pickingSource.value = null;
  dragState.value = null;
  activeDragNode = null;
  connectMode.value = !connectMode.value;
  if (cy) cy.autoungrabify(connectMode.value);
}

function startPickingFrom(nodeData) {
  closeContextMenu();
  if (!cy || !nodeData?.file_path) return;
  const srcNode = cy.getElementById(nodeData.id);
  if (!srcNode || !srcNode.length) return;
  const pos = srcNode.renderedPosition();
  pickingSource.value = nodeData;
  dragState.value = {
    source: nodeData,
    x1: pos.x,
    y1: pos.y,
    x2: pos.x,
    y2: pos.y,
    hoverTarget: null,
  };
}

function findTargetNodeAt(clientX, clientY, sourceId) {
  if (!cy || !container.value) return null;
  const rect = container.value.getBoundingClientRect();
  const px = clientX - rect.left;
  const py = clientY - rect.top;
  let best = null;
  let bestDist = 26;
  for (const node of cy.nodes().toArray()) {
    const d = node.data();
    if (!d.file_path || d.id === sourceId) continue;
    const p = node.renderedPosition();
    const dist = Math.hypot(p.x - px, p.y - py);
    if (dist < bestDist) {
      bestDist = dist;
      best = { data: d, x: p.x, y: p.y };
    }
  }
  return best;
}

function onPointerMove(e) {
  if (!dragState.value || !container.value || !cy) return;
  const rect = container.value.getBoundingClientRect();
  const srcEl = cy.getElementById(dragState.value.source.id);
  const srcPos = srcEl && srcEl.length ? srcEl.renderedPosition() : null;
  const px = e.clientX - rect.left;
  const py = e.clientY - rect.top;
  const hit = findTargetNodeAt(e.clientX, e.clientY, dragState.value.source.id);
  dragState.value = {
    ...dragState.value,
    x1: srcPos ? srcPos.x : dragState.value.x1,
    y1: srcPos ? srcPos.y : dragState.value.y1,
    x2: hit ? hit.x : px,
    y2: hit ? hit.y : py,
    hoverTarget: hit ? hit.data : null,
  };
}

function onPointerUp(e) {
  if (!activeDragNode) return;
  const srcData = activeDragNode;
  activeDragNode = null;
  if (shiftGrabbedNode) {
    shiftGrabbedNode.grabify();
    shiftGrabbedNode = null;
  }
  const hit = findTargetNodeAt(e.clientX, e.clientY, srcData.id);
  dragState.value = null;
  if (hit) {
    emit("link-notes", { source: srcData, target: hit.data });
  }
}

function onGlobalKeyDown(e) {
  if (e.key === "Escape") {
    closeContextMenu();
    if (pickingSource.value || dragState.value || connectMode.value) {
      cancelLinking();
    }
  }
}

function onGlobalClick() {
  if (ctxMenu.value) closeContextMenu();
}

function openNodeCtxMenu(nodeData, renderedPos) {
  if (!stageWrap.value || !nodeData?.file_path) return;
  const rect = stageWrap.value.getBoundingClientRect();
  const menuW = 190;
  const menuH = 165;
  const x = Math.max(8, Math.min(renderedPos.x + 8, rect.width - menuW - 8));
  const y = Math.max(8, Math.min(renderedPos.y + 8, rect.height - menuH - 8));
  ctxMenu.value = { kind: "node", x, y, data: nodeData };
}

function openEdgeCtxMenu(edgeEl, renderedPos) {
  if (!stageWrap.value) return;
  const d = edgeEl.data();
  if (d.broken) return;
  const srcData = edgeEl.source().data();
  const dstData = edgeEl.target().data();
  if (!srcData?.file_path || !dstData?.file_path) return;
  const rect = stageWrap.value.getBoundingClientRect();
  const menuW = 180;
  const menuH = 54;
  const x = Math.max(8, Math.min(renderedPos.x + 8, rect.width - menuW - 8));
  const y = Math.max(8, Math.min(renderedPos.y + 8, rect.height - menuH - 8));
  ctxMenu.value = {
    kind: "edge",
    x,
    y,
    data: {
      sourcePath: srcData.file_path,
      sourceLabel: srcData.label,
      targetPath: dstData.file_path,
      targetLabel: dstData.label,
      relationType: d.relation_type || "links_to",
      bidirectional: Boolean(d.bidirectional),
    },
  };
}

function triggerRemoveEdge() {
  if (!ctxMenu.value || ctxMenu.value.kind !== "edge") return;
  const info = ctxMenu.value.data;
  closeContextMenu();
  emit("unlink-edge", info);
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
  closeContextMenu();

  cy = cytoscape({
    container: container.value,
    elements: buildElements(),
    style: cyStyle(resolvedTheme.value === "dark"),
    minZoom: 0.25,
    maxZoom: 4,
    wheelSensitivity: 0.25,
    autoungrabify: connectMode.value,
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

  cy.on("mousedown touchstart", "node", (evt) => {
    const node = evt.target;
    const d = node.data();
    const orig = evt.originalEvent;
    if (!d.file_path) return;
    if (orig && orig.button === 2) return;

    const shouldDragConnect =
      connectMode.value || Boolean(orig && orig.shiftKey);
    if (!shouldDragConnect || pickingSource.value) return;

    if (!connectMode.value && orig?.shiftKey) {
      node.ungrabify();
      shiftGrabbedNode = node;
    }
    const pos = node.renderedPosition();
    activeDragNode = d;
    dragState.value = {
      source: d,
      x1: pos.x,
      y1: pos.y,
      x2: pos.x,
      y2: pos.y,
      hoverTarget: null,
    };
  });

  cy.on("tap", "node", (evt) => {
    closeContextMenu();
    const d = evt.target.data();
    if (pickingSource.value) {
      const src = pickingSource.value;
      pickingSource.value = null;
      dragState.value = null;
      if (d.file_path && d.id !== src.id) {
        emit("link-notes", { source: src, target: d });
      }
      return;
    }
    selected.value = d;
    applyFocusHighlight();
    scheduleDeclutter();
  });

  cy.on("tap", (evt) => {
    closeContextMenu();
    if (evt.target === cy) {
      if (pickingSource.value) {
        pickingSource.value = null;
        dragState.value = null;
        return;
      }
      selected.value = null;
      applyFocusHighlight();
      scheduleDeclutter();
    }
  });

  cy.on("cxttap", "node", (evt) => {
    evt.originalEvent?.preventDefault?.();
    const d = evt.target.data();
    selected.value = d;
    applyFocusHighlight();
    scheduleDeclutter();
    openNodeCtxMenu(d, evt.renderedPosition);
  });

  cy.on("cxttap", "edge", (evt) => {
    evt.originalEvent?.preventDefault?.();
    openEdgeCtxMenu(evt.target, evt.renderedPosition);
  });

  cy.on("cxttap", (evt) => {
    if (evt.target === cy) {
      evt.originalEvent?.preventDefault?.();
      closeContextMenu();
    }
  });

  cy.on("mouseover", "node", (evt) => {
    hoveredId = evt.target.id();
    if (container.value) {
      container.value.style.cursor = isLinkingActive.value
        ? "crosshair"
        : "pointer";
    }
    applyFocusHighlight();
    scheduleDeclutter();
  });

  cy.on("mouseout", "node", () => {
    hoveredId = null;
    if (container.value) {
      container.value.style.cursor = isLinkingActive.value ? "crosshair" : "";
    }
    applyFocusHighlight();
    scheduleDeclutter();
  });

  cy.on("zoom pan resize", () => {
    closeContextMenu();
    scheduleDeclutter();
  });
  cy.on("layoutstop", () => {
    applyFocusHighlight();
    scheduleDeclutter(true);
  });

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
  () => {
    cancelLinking();
    load(null);
  },
);
watch(
  () => props.refreshToken,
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

onMounted(() => {
  load(null);
  window.addEventListener("pointermove", onPointerMove);
  window.addEventListener("pointerup", onPointerUp);
  window.addEventListener("keydown", onGlobalKeyDown);
  window.addEventListener("click", onGlobalClick);
});
onBeforeUnmount(() => {
  window.removeEventListener("pointermove", onPointerMove);
  window.removeEventListener("pointerup", onPointerUp);
  window.removeEventListener("keydown", onGlobalKeyDown);
  window.removeEventListener("click", onGlobalClick);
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
      <button
        type="button"
        :class="connectMode ? 'primary' : 'secondary'"
        :aria-pressed="connectMode"
        @click="toggleConnectMode"
      >
        <Link2 />{{ t("graph.connectMode") }}
      </button>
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

    <div v-if="isLinkingActive" class="row connect-banner">
      <Link2 />
      <span>{{
        pickingSource
          ? t("graph.pickingHint", { name: pickingSource.label })
          : t("graph.connectHint")
      }}</span>
      <div class="spacer"></div>
      <kbd class="kbd">Esc</kbd>
      <button class="secondary sm" type="button" @click="cancelLinking">
        <X />{{ t("graph.cancelConnect") }}
      </button>
    </div>

    <div v-if="stats" class="graph-metrics">
      <span class="graph-metric">{{ t("graph.notes") }} <strong class="num">{{ stats.total_notes }}</strong></span>
      <span class="graph-metric">{{ t("graph.loaded") }} <strong class="num">{{ loadedCount }}</strong></span>
      <span class="graph-metric">{{ t("graph.bi") }} <strong class="num">{{ stats.bidirectional_pairs }}</strong></span>
      <span class="graph-metric">{{ t("graph.iso") }} <strong class="num">{{ stats.isolated_notes }}</strong></span>
      <span class="graph-metric" :class="{ 'has-broken': stats.broken_links > 0 }">{{ t("graph.brk") }} <strong class="num">{{ stats.broken_links }}</strong></span>
      <span v-if="stats.truncated" class="pill warn">{{ t("graph.truncated") }}</span>
    </div>

    <div v-if="err" class="err row" role="alert">
      <AlertTriangle />{{ err }}
    </div>

    <div class="card graph-stage">
      <div
        ref="stageWrap"
        class="graph-canvas-wrap"
        :class="{ connecting: isLinkingActive }"
        @contextmenu.prevent
      >
        <div ref="container" class="cy-canvas"></div>
        <svg v-if="dragState" class="connect-overlay" aria-hidden="true">
          <line
            class="connect-line"
            :x1="dragState.x1"
            :y1="dragState.y1"
            :x2="dragState.x2"
            :y2="dragState.y2"
          />
          <circle
            class="connect-dot"
            :cx="dragState.x1"
            :cy="dragState.y1"
            r="5"
          />
          <circle
            v-if="dragState.hoverTarget"
            class="connect-target-ring"
            :cx="dragState.x2"
            :cy="dragState.y2"
            r="11"
          />
        </svg>

        <div
          v-if="ctxMenu"
          class="ctx-menu card"
          :style="{ left: ctxMenu.x + 'px', top: ctxMenu.y + 'px' }"
          role="menu"
          @click.stop
        >
          <template v-if="ctxMenu.kind === 'node'">
            <button
              type="button"
              role="menuitem"
              @click="
                emit('open-note', ctxMenu.data.file_path);
                closeContextMenu();
              "
            >
              <ExternalLink />{{ t("graph.open") }}
            </button>
            <button
              type="button"
              role="menuitem"
              @click="startPickingFrom(ctxMenu.data)"
            >
              <Link2 />{{ t("graph.startConnect") }}
            </button>
            <button
              type="button"
              role="menuitem"
              @click="
                emit('link-notes', { source: ctxMenu.data, target: null });
                closeContextMenu();
              "
            >
              <Link2 />{{ t("graph.manageLinks") }}
            </button>
            <button
              v-if="ctxMenu.data.entity_id != null"
              type="button"
              role="menuitem"
              @click="
                load(ctxMenu.data.entity_id);
                closeContextMenu();
              "
            >
              <GitBranch />{{ t("graph.expand") }}
            </button>
          </template>
          <template v-else-if="ctxMenu.kind === 'edge'">
            <button
              type="button"
              role="menuitem"
              class="danger"
              @click="triggerRemoveEdge"
            >
              <Trash2 />{{ t("graph.removeEdge") }}
            </button>
          </template>
        </div>
      </div>

      <div v-if="selected" class="row graph-detail">
        <div class="graph-detail-info">
          <strong>{{ selected.label }}</strong>
          <div v-if="selected.file_path" class="graph-detail-meta">
            <span class="mono">{{ selected.file_path }}</span>
            <span class="num">{{ t("graph.degreeLabel", { n: selected.degree }) }}</span>
          </div>
          <p v-else>{{ t("graph.brokenTarget") }}</p>
        </div>
        <div class="spacer"></div>
        <button
          v-if="selected.file_path"
          class="secondary"
          type="button"
          @click="emit('link-notes', { source: selected, target: null })"
          :disabled="loading"
        >
          <Link2 />{{ t("graph.link") }}
        </button>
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
