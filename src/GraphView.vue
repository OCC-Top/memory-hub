<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from "vue";
import cytoscape from "cytoscape";
import { RefreshCw, ExternalLink, GitBranch, AlertTriangle } from "@lucide/vue";

const props = defineProps({
  project: { type: String, required: true },
  api: { type: Function, required: true },
});
const emit = defineEmits(["open-note"]);

const container = ref(null);
const loading = ref(false);
const err = ref("");
const limit = ref(60);
const filter = ref("all");
const stats = ref(null);
const selected = ref(null);

let cy = null;
let loadedNodes = new Map();
let loadedEdges = new Map();

function buildElements() {
  const nodes = Array.from(loadedNodes.values());
  const edges = Array.from(loadedEdges.values());
  const keepNodeIds = new Set();

  if (filter.value === "all") {
    nodes.forEach((n) => keepNodeIds.add(n.id));
  } else if (filter.value === "isolated") {
    nodes.filter((n) => n.kind === "isolated").forEach((n) => keepNodeIds.add(n.id));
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
    style: [
      {
        selector: "node",
        style: {
          label: "data(label)",
          "font-size": 11,
          color: "#1b3435",
          "text-valign": "bottom",
          "text-margin-y": 5,
          "background-color": "#087968",
          width: 24,
          height: 24,
          "text-max-width": 120,
          "text-wrap": "ellipsis",
        },
      },
      {
        selector: 'node[kind = "isolated"]',
        style: {
          "background-color": "#fff1dc",
          "border-color": "#b27727",
          "border-width": 2,
        },
      },
      {
        selector: 'node[kind = "broken"]',
        style: {
          shape: "diamond",
          "background-color": "#fff0ee",
          "border-color": "#b43d38",
          "border-width": 2,
          "border-style": "dashed",
          color: "#b43d38",
        },
      },
      {
        selector: "node:selected",
        style: {
          "border-color": "#132f30",
          "border-width": 3,
        },
      },
      {
        selector: "edge",
        style: {
          width: 1.6,
          "line-color": "#9bb7b2",
          "target-arrow-color": "#9bb7b2",
          "target-arrow-shape": "triangle",
          "curve-style": "bezier",
          "arrow-scale": 0.9,
        },
      },
      {
        selector: "edge[?bidirectional]",
        style: {
          width: 2.6,
          "line-color": "#087968",
          "target-arrow-color": "#087968",
          "source-arrow-color": "#087968",
          "source-arrow-shape": "triangle",
        },
      },
      {
        selector: "edge[?broken]",
        style: {
          "line-style": "dashed",
          "line-color": "#d16a64",
          "target-arrow-color": "#d16a64",
        },
      },
    ],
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

watch(() => props.project, () => load(null));
watch(filter, () => renderCy());
watch(limit, () => load(null));
onMounted(() => load(null));
onBeforeUnmount(() => {
  if (cy) cy.destroy();
});
</script>

<template>
  <div class="graph-wrap">
    <div class="row graph-bar card">
      <div class="row filter-group">
        <button
          v-for="[k, label] in [
            ['all', '全部'],
            ['bidirectional', '双向链接'],
            ['isolated', '孤立笔记'],
            ['broken', '断链'],
          ]"
          :key="k"
          :class="{ selected: filter === k }"
          @click="filter = k"
        >
          {{ label }}
        </button>
      </div>
      <div class="spacer"></div>
      <label class="inline-label">
        节点上限
        <select v-model.number="limit" :disabled="loading">
          <option :value="30">30</option>
          <option :value="60">60</option>
          <option :value="120">120</option>
          <option :value="200">200</option>
        </select>
      </label>
      <button @click="load(null)" :disabled="loading">
        <RefreshCw :class="{ spin: loading }" />重置视图
      </button>
    </div>

    <div v-if="stats" class="row graph-meta">
      <span class="pill">笔记 {{ stats.total_notes }}</span>
      <span class="pill">已加载 {{ loadedNodes.size }}</span>
      <span class="pill">双向 {{ stats.bidirectional_pairs }}</span>
      <span class="pill warn">孤立 {{ stats.isolated_notes }}</span>
      <span class="pill bad">断链 {{ stats.broken_links }}</span>
      <span v-if="stats.truncated" class="pill warn">
        已按上限截断，可点击节点展开一跳关系
      </span>
    </div>

    <div v-if="err" class="err row">
      <AlertTriangle />{{ err }}
    </div>

    <div class="card graph-stage">
      <div ref="container" class="cy-canvas"></div>
      <div v-if="selected" class="row graph-detail">
        <div>
          <strong>{{ selected.label }}</strong>
          <p v-if="selected.file_path">{{ selected.file_path }} · 关联度 {{ selected.degree }}</p>
          <p v-else>断链目标（当前项目未找到对应笔记）</p>
        </div>
        <div class="spacer"></div>
        <button
          v-if="selected.entity_id != null"
          @click="load(selected.entity_id)"
          :disabled="loading"
        >
          <GitBranch />展开一跳关系
        </button>
        <button
          v-if="selected.file_path"
          class="primary"
          @click="emit('open-note', selected.file_path)"
        >
          <ExternalLink />打开原笔记
        </button>
      </div>
    </div>
  </div>
</template>
