<script setup>
import { ref, computed, onMounted, onBeforeUnmount, defineAsyncComponent } from "vue";
import {
  Layers,
  LayoutDashboard,
  BookOpen,
  Share2,
  Folders,
  KeyRound,
  LogOut,
  Search,
  Plus,
  FileText,
  ArrowUpRight,
  RefreshCw,
  Menu,
  X,
  Pencil,
  Trash2,
  Check,
  Copy,
  ShieldCheck,
  Globe,
  PanelLeft,
  ArrowLeft,
  ArrowRight,
  Download,
  AlertTriangle,
  Inbox,
  Link2,
  LockKeyhole,
  SlidersHorizontal,
  CircleHelp,
} from "@lucide/vue";
import MarkdownIt from "markdown-it";
import DOMPurify from "dompurify";
import LoginView from "./components/LoginView.vue";
import PrefSwitcher from "./components/PrefSwitcher.vue";
import LinkModal from "./components/LinkModal.vue";
import SearchSettingsModal from "./components/SearchSettingsModal.vue";
import { useI18n } from "./i18n/index.js";
const GraphView = defineAsyncComponent(() => import("./GraphView.vue"));

const { t, te, formatTime: time } = useI18n();
const md = new MarkdownIt({ html: false, breaks: true });
const nav = [
  ["overview", LayoutDashboard],
  ["library", BookOpen],
  ["graph", Share2],
  ["projects", Folders],
  ["tokens", KeyRound],
];
const addLabels = ["newNote", "newNote", "newNote", "newProject", "createToken"];
const logged = ref(null),
  pw = ref(""),
  tab = ref(0),
  project = ref("main"),
  data = ref({ projects: [], db: {} }),
  keys = ref([]),
  backup = ref({ configured: false }),
  auditRows = ref([]),
  retentionDays = ref(90),
  auditAgent = ref(""),
  auditOutcome = ref(""),
  auditCategory = ref(""),
  auditTipOpen = ref(false),
  loadingList = ref(false),
  loadingAudit = ref(false),
  searchInput = ref(null),
  busy = ref(false),
  error = ref(""),
  toast = ref(""),
  mobile = ref(false);
const rows = ref([]),
  note = ref(null),
  modal = ref(""),
  draft = ref({}),
  query = ref(""),
  mode = ref("hybrid"),
  page = ref(1),
  more = ref(false),
  secret = ref(""),
  name = ref(""),
  scope = ref("read"),
  days = ref(30),
  projectMode = ref("scoped"),
  selectedProjects = ref([]),
  chosen = ref(null),
  editKeyForm = ref({
    id: null,
    name: "",
    scope: "read",
    project_mode: "scoped",
    allowed_projects: [],
    extend_days: 0,
    rotate: false,
    expires: 0,
    legacy: false,
  }),
  graphVersion = ref(0),
  linkState = ref({ open: false, source: null, target: null }),
  pwForm = ref({ current: "", next: "", confirm: "" }),
  relaxedSearch = ref(false),
  searchSettingsOpen = ref(false),
  searchSettings = ref({
    min_similarity: 0.38,
    preferred_model: "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    active_model: null,
    active_dimensions: null,
    models: [],
    switch_command: "",
  });

const render = (s) =>
  DOMPurify.sanitize(
    md.render(s.replace(/^---\r?\n[\s\S]*?\r?\n---(\r?\n|$)/, "")),
    { FORBID_TAGS: ["img", "style", "form", "input"], FORBID_ATTR: ["style"] },
  );
const active = (k) => !k.revoked && k.expires > Date.now() / 1000;
const address = location.origin + "/mcp";
const pageKey = computed(() => nav[tab.value][0]);
const dbOnline = computed(() => Boolean(data.value.db?.pg));
const stats = computed(() => [
  [
    "notes",
    data.value.projects.reduce((s, p) => s + (p.notes || 0), 0),
    () => go(1),
  ],
  ["vectors", data.value.db.vectors, () => (searchSettingsOpen.value = true)],
  ["projects", data.value.projects.length, () => go(3)],
  ["activeTokens", keys.value.filter(active).length, () => go(4)],
]);
const projectShares = computed(() => {
  const list = [...data.value.projects].sort((a, b) => (b.notes || 0) - (a.notes || 0));
  const total = list.reduce((s, p) => s + (p.notes || 0), 0);
  if (!total || list.length < 1) return [];
  return list.map((p, idx) => ({
    name: p.name,
    notes: p.notes || 0,
    pct: Math.round(((p.notes || 0) / total) * 100),
    isCurrent: p.name === project.value,
    tone: p.name === project.value ? "current" : idx % 2 === 1 ? "alt-1" : "alt-2",
  }));
});
const serviceRows = computed(() => [
  ["Basic Memory", dbOnline.value ? t("overview.mcpConnected") : t("app.offline")],
  ["PostgreSQL", (data.value.db.pg || "").split(" ")[0] || t("app.empty")],
  ["pgvector", data.value.db.vector || t("app.empty")],
  [t("overview.model"), searchSettings.value.active_model || t("app.empty")],
  [t("overview.dimensions"), data.value.db.dimensions || t("overview.waitingIndex")],
  [t("overview.dbSize"), ((data.value.db.bytes || 0) / 1048576).toFixed(1) + " MB"],
]);
const coverage = computed(
  () =>
    (backup.value.coverage || [])
      .map((c) => te("backup.cov." + c, c))
      .join(t("backup.sep")) || t("app.empty"),
);
const legacyCount = computed(
  () => keys.value.filter((k) => active(k) && k.legacy_all_projects).length,
);
const modalTitle = computed(
  () =>
    ({
      edit: draft.value.checksum ? t("modal.editNote") : t("modal.newNote"),
      delete: t("modal.deleteNote"),
      revoke: t("modal.revokeToken"),
      key: t("modal.createToken"),
      project: t("modal.newProject"),
      secret: t("modal.saveToken"),
      password: t("modal.changePassword"),
      editKey: editKeyForm.value.legacy
        ? t("modal.upgradeLegacy")
        : t("modal.editToken"),
      purgeKey: t("modal.purgeToken"),
    })[modal.value],
);
const outcomeClass = (o) => (o === "ok" ? "" : o === "denied" ? "bad" : "warn");

let timeout;
function notify(msg) {
  toast.value = msg;
  clearTimeout(timeout);
  timeout = setTimeout(() => (toast.value = ""), 2800);
}
async function api(path, body, method) {
  const r = await fetch("/api/" + path, {
    method: method || (body ? "POST" : "GET"),
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const j = await r.json();
  if (!r.ok) {
    if (r.status === 401) {
      logged.value = false;
      close();
      note.value = null;
      rows.value = [];
      keys.value = [];
      auditRows.value = [];
    }
    throw Error(typeof j.detail === "string" ? j.detail : t("error.checkInput"));
  }
  return j;
}
async function run(fn) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await fn();
  } catch (e) {
    error.value = e.message;
  } finally {
    busy.value = false;
    if (logged.value === null) logged.value = false;
  }
}
function close() {
  modal.value = "";
  secret.value = "";
  draft.value = {};
  pwForm.value = { current: "", next: "", confirm: "" };
  error.value = "";
}
function readUrlState() {
  const sp = new URLSearchParams(window.location.search);
  const tKey = sp.get("tab");
  const idx = nav.findIndex(([k]) => k === tKey);
  if (idx >= 0) tab.value = idx;
  const p = sp.get("project");
  if (p) project.value = p;
  if (sp.has("q")) query.value = sp.get("q") || "";
  const m = sp.get("mode");
  if (m === "hybrid" || m === "vector" || m === "text") mode.value = m;
  if (sp.has("agent")) auditAgent.value = sp.get("agent") || "";
  if (sp.has("category")) auditCategory.value = sp.get("category") || "";
  if (sp.has("outcome")) auditOutcome.value = sp.get("outcome") || "";
}
function syncUrlState() {
  const sp = new URLSearchParams();
  if (tab.value > 0) sp.set("tab", nav[tab.value][0]);
  if (project.value) sp.set("project", project.value);
  if (tab.value === 1) {
    if (query.value.trim()) sp.set("q", query.value.trim());
    if (mode.value !== "hybrid") sp.set("mode", mode.value);
  }
  if (tab.value === 4) {
    if (auditAgent.value) sp.set("agent", auditAgent.value);
    if (auditCategory.value) sp.set("category", auditCategory.value);
    if (auditOutcome.value) sp.set("outcome", auditOutcome.value);
  }
  const qs = sp.toString();
  const next = qs ? `${location.pathname}?${qs}` : location.pathname;
  if (next !== `${location.pathname}${location.search}`) {
    history.replaceState(null, "", next);
  }
}
function onPopState() {
  readUrlState();
  if (logged.value) run(refresh);
}
function onGlobalKey(e) {
  if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
  const tag = e.target?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable) return;
  if (tab.value === 1 && !modal.value && searchInput.value) {
    e.preventDefault();
    searchInput.value.focus();
  }
}
async function list(opts = {}) {
  loadingList.value = true;
  try {
    const q = query.value.trim(),
      p = { project: project.value, page: page.value };
    if (q) {
      p.q = q;
      p.mode = mode.value;
      if (opts.minSim != null) p.min_similarity = opts.minSim;
    }
    const r = await api((q ? "search?" : "notes?") + new URLSearchParams(p));
    rows.value = r.rows;
    more.value = r.more;
    if (opts.clearNote !== false) note.value = null;
  } finally {
    loadingList.value = false;
  }
}
async function loadAudit() {
  loadingAudit.value = true;
  try {
    const params = new URLSearchParams({ limit: "80" });
    if (auditAgent.value) params.set("agent_id", auditAgent.value);
    if (auditOutcome.value) params.set("outcome", auditOutcome.value);
    if (auditCategory.value) params.set("category", auditCategory.value);
    const res = await api("audit?" + params);
    auditRows.value = res.rows;
    retentionDays.value = res.retention_days;
    syncUrlState();
  } finally {
    loadingAudit.value = false;
  }
}
async function refresh() {
  const s = await api("status");
  data.value = s;
  if (!s.projects.find((p) => p.name === project.value))
    project.value = s.projects[0]?.name || "main";
  keys.value = await api("keys");
  backup.value = await api("backup");
  try {
    searchSettings.value = await api("search/settings");
  } catch {
    /* keep defaults if endpoint unavailable */
  }
  syncUrlState();
  if (tab.value === 4) await loadAudit();
  await list();
  logged.value = true;
}
onMounted(() => {
  readUrlState();
  window.addEventListener("popstate", onPopState);
  window.addEventListener("keydown", onGlobalKey);
  run(async () => {
    try {
      await refresh();
    } catch (e) {
      if (logged.value !== false) throw e;
    }
  });
});
onBeforeUnmount(() => {
  window.removeEventListener("popstate", onPopState);
  window.removeEventListener("keydown", onGlobalKey);
});
function login() {
  run(async () => {
    await api("login", { password: pw.value });
    pw.value = "";
    await refresh();
  });
}
function openPasswordModal() {
  mobile.value = false;
  pwForm.value = { current: "", next: "", confirm: "" };
  error.value = "";
  modal.value = "password";
}
function updatePassword() {
  run(async () => {
    const f = pwForm.value;
    if (f.next.length < 12) throw Error(t("error.passwordTooShort"));
    if (f.next !== f.confirm) throw Error(t("error.passwordMismatch"));
    await api("password", {
      current_password: f.current,
      new_password: f.next,
    });
    close();
    notify(t("toast.passwordChanged"));
  });
}
function logout() {
  run(async () => {
    await api("logout", {});
    location.reload();
  });
}
function go(i, p = project.value) {
  run(async () => {
    mobile.value = false;
    tab.value = i;
    project.value = p;
    query.value = "";
    relaxedSearch.value = false;
    page.value = 1;
    note.value = null;
    syncUrlState();
    await refresh();
  });
}
function find(n = 1) {
  run(async () => {
    relaxedSearch.value = false;
    page.value = n;
    syncUrlState();
    await list();
  });
}
function findBelowThreshold() {
  run(async () => {
    relaxedSearch.value = true;
    page.value = 1;
    await list({ minSim: 0.05 });
  });
}
function onSearchSettingsSaved(updated) {
  searchSettings.value = updated;
  notify(t("searchSettings.saved"));
  if (query.value.trim() && tab.value === 1) {
    relaxedSearch.value = false;
    page.value = 1;
    run(list);
  }
}
function open(r) {
  run(async () => {
    note.value = await api(
      "read?" +
        new URLSearchParams({
          project: project.value,
          path: r.file_path || r.entity || r.permalink,
        }),
    );
    tab.value = 1;
  });
}
function openByPath(filePath) {
  open({ file_path: filePath });
}
function openLinkModal(source, target = null) {
  if (!source?.file_path) return;
  linkState.value = { open: true, source, target };
}
function closeLinkModal() {
  linkState.value = { open: false, source: null, target: null };
}
async function onLinkChanged({ action }) {
  notify(t(action === "unlinked" ? "toast.unlinked" : "toast.linked"));
  graphVersion.value += 1;
  if (note.value?.file_path) {
    try {
      note.value = await api(
        "read?" +
          new URLSearchParams({
            project: project.value,
            path: note.value.file_path,
          }),
      );
    } catch {
      /* ignore refresh errors if note moved */
    }
  }
}
function unlinkEdge(info) {
  run(async () => {
    await api("relations/delete", {
      project: project.value,
      source_path: info.sourcePath,
      relation_type: info.relationType,
      target: info.targetLabel,
    });
    if (info.bidirectional && info.targetPath && info.sourceLabel) {
      try {
        await api("relations/delete", {
          project: project.value,
          source_path: info.targetPath,
          relation_type: info.relationType,
          target: info.sourceLabel,
        });
      } catch {
        /* reverse line may have different relation_type */
      }
    }
    notify(t("toast.unlinked"));
    graphVersion.value += 1;
  });
}
function edit(n) {
  draft.value = n
    ? { path: n.file_path, checksum: n.checksum, content: n.content }
    : { title: "", path: "", content: "" };
  modal.value = "edit";
}
function save() {
  run(async () => {
    const d = draft.value;
    const path = d.path.trim().replace(/\.md$/i, "") + ".md";
    if (!d.checksum && !d.title?.trim()) throw Error(t("error.titleRequired"));
    const saved = await api("write", { ...d, path, project: project.value });
    close();
    notify(t("toast.saved"));
    tab.value = 1;
    query.value = "";
    page.value = 1;
    await refresh();
    note.value = await api(
      "read?" +
        new URLSearchParams({
          project: project.value,
          path: saved.file_path || path,
        }),
    );
  });
}
function remove() {
  run(async () => {
    const n = note.value;
    await api("delete", {
      path: n.file_path,
      project: project.value,
      checksum: n.checksum,
    });
    close();
    notify(t("toast.deleted"));
    note.value = null;
    await refresh();
  });
}
function create() {
  run(async () => {
    if (modal.value === "project") {
      await api("projects", { name: name.value });
      close();
      notify(t("toast.projectCreated"));
      await refresh();
    } else {
      if (projectMode.value === "scoped" && !selectedProjects.value.length) {
        throw Error(t("error.scopedRequired"));
      }
      const k = await api("keys", {
        name: name.value.trim(),
        scope: scope.value,
        days: days.value,
        project_mode: projectMode.value,
        allowed_projects:
          projectMode.value === "scoped" ? selectedProjects.value : [],
      });
      secret.value = k.token;
      modal.value = "secret";
      keys.value = await api("keys");
    }
  });
}
function revoke() {
  run(async () => {
    await api("keys/" + chosen.value.id, null, "DELETE");
    close();
    notify(t("toast.revoked"));
    keys.value = await api("keys");
  });
}
function openEditKey(k) {
  const currentProj = data.value.projects.find((p) => p.name === project.value);
  const initialMode = k.legacy_all_projects ? "scoped" : k.project_mode;
  const initialProjects =
    k.allowed_projects && k.allowed_projects.length
      ? [...k.allowed_projects]
      : initialMode === "scoped" && currentProj?.external_id
        ? [currentProj.external_id]
        : [];
  editKeyForm.value = {
    id: k.id,
    name: k.name,
    scope: k.scope,
    project_mode: initialMode,
    allowed_projects: initialProjects,
    extend_days: 0,
    rotate: false,
    expires: k.expires,
    legacy: Boolean(k.legacy_all_projects),
  };
  error.value = "";
  modal.value = "editKey";
}
function saveKeyChanges() {
  run(async () => {
    const f = editKeyForm.value;
    if (f.project_mode === "scoped" && !f.allowed_projects.length) {
      throw Error(t("error.scopedRequired"));
    }
    const res = await api(
      "keys/" + f.id,
      {
        name: f.name.trim(),
        scope: f.scope,
        project_mode: f.project_mode,
        allowed_projects:
          f.project_mode === "scoped" ? f.allowed_projects : [],
        extend_days: Number(f.extend_days) || 0,
        rotate: Boolean(f.rotate),
      },
      "PATCH",
    );
    keys.value = await api("keys");
    if (res.token) {
      secret.value = res.token;
      modal.value = "secret";
    } else {
      close();
      notify(t("toast.tokenUpdated"));
    }
  });
}
function purgeKey() {
  run(async () => {
    await api("keys/" + chosen.value.id + "?permanent=true", null, "DELETE");
    close();
    notify(t("toast.tokenPurged"));
    keys.value = await api("keys");
  });
}
const previewNewExpiry = computed(() => {
  const f = editKeyForm.value;
  if (!f.expires || !f.extend_days || Number(f.extend_days) <= 0) return "";
  const base = Math.max(Number(f.expires), Math.floor(Date.now() / 1000));
  return time(base + Number(f.extend_days) * 86400);
});
function pruneAudit() {
  run(async () => {
    const res = await api("audit/prune", {
      days: retentionDays.value,
      save_default: true,
    });
    notify(t("toast.pruned", { n: res.deleted }));
    await loadAudit();
  });
}
function exportAudit(format) {
  const params = new URLSearchParams({ format });
  if (auditAgent.value) params.set("agent_id", auditAgent.value);
  if (auditOutcome.value) params.set("outcome", auditOutcome.value);
  if (auditCategory.value) params.set("category", auditCategory.value);
  window.open("/api/audit/export?" + params.toString(), "_blank");
}
function add() {
  name.value = "";
  scope.value = "read";
  days.value = 30;
  projectMode.value = "scoped";
  const currentProj = data.value.projects.find((p) => p.name === project.value);
  selectedProjects.value = currentProj?.external_id
    ? [currentProj.external_id]
    : [];
  if (tab.value < 3) edit(null);
  else modal.value = tab.value === 3 ? "project" : "key";
}
async function copy(v) {
  try {
    await navigator.clipboard.writeText(v);
    notify(t("toast.copied"));
  } catch {
    error.value = t("error.copyManual");
  }
}
function onModalKey(e) {
  if (e.key === "Escape" && !busy.value) close();
}
</script>

<template>
  <LoginView
    v-if="logged === false"
    v-model="pw"
    :busy="busy"
    :error="error"
    @login="login"
  />
  <div v-else-if="logged === null" class="login boot">
    <div class="boot-inner">
      <span class="brand-mark"><Layers /></span>
      <span>{{ t("app.connecting") }}</span>
    </div>
  </div>
  <template v-else>
    <div v-if="mobile" class="scrim" @click="mobile = false"></div>
    <aside class="sidebar" :class="{ shown: mobile }">
      <div class="row side-top">
        <div class="brand"><Layers />Memory Hub</div>
        <button
          class="icon close-nav"
          type="button"
          :aria-label="t('app.closeMenu')"
          @click="mobile = false"
        >
          <X />
        </button>
      </div>
      <nav class="side-nav">
        <button
          v-for="([key, icon], i) in nav"
          :key="key"
          :class="{ active: tab === i }"
          :aria-current="tab === i ? 'page' : undefined"
          @click="go(i)"
        >
          <component :is="icon" />{{ t("nav." + key) }}
        </button>
      </nav>
      <div class="spacer"></div>
      <div class="side-prefs"><PrefSwitcher /></div>
      <div class="foot">
        <span class="foot-dot" :class="{ off: !dbOnline }"></span>
        <span>Basic Memory</span>
        <span class="foot-state">{{ dbOnline ? t("app.online") : t("app.offline") }}</span>
      </div>
      <button class="logout" type="button" @click="openPasswordModal">
        <LockKeyhole />{{ t("app.changePassword") }}
      </button>
      <button class="logout" type="button" @click="logout">
        <LogOut />{{ t("app.logout") }}
      </button>
    </aside>
    <main class="main">
      <header class="topbar">
        <button
          class="icon menu"
          :aria-label="t('app.openMenu')"
          :aria-expanded="mobile"
          @click="mobile = true"
        >
          <Menu />
        </button>
        <h1 class="page-title">{{ t("page." + pageKey + ".title") }}</h1>
        <div class="spacer"></div>
        <select
          class="project-select"
          :aria-label="t('app.currentProject')"
          :value="project"
          :disabled="busy"
          @change="go(tab, $event.target.value)"
        >
          <option v-for="p in data.projects" :key="p.name">{{ p.name }}</option>
        </select>
        <button class="primary topbar-cta" :disabled="busy" @click="add">
          <Plus /><span class="hide-sm">{{ t("action." + addLabels[tab]) }}</span>
        </button>
        <button
          class="icon"
          :title="t('app.refresh')"
          :aria-label="t('app.refresh')"
          @click="run(refresh)"
        >
          <RefreshCw :class="{ spin: busy }" />
        </button>
        <div class="top-prefs"><PrefSwitcher /></div>
      </header>
      <section class="content">
        <div v-if="error && !modal" class="err" role="alert">
          <AlertTriangle />{{ error }}
        </div>
        <div :key="pageKey" class="view-enter">

        <template v-if="tab === 0">
          <div class="stats">
            <button
              v-for="[key, v, handler] in stats"
              :key="key"
              class="card stat"
              @click="handler"
            >
              <span class="stat-label">{{ t("stats." + key) }}</span>
              <b>{{ v ?? t("app.empty") }}</b>
            </button>
          </div>
          <div class="overview">
            <div class="card">
              <div class="row cap">
                <h2>{{ t("overview.recent") }}</h2>
                <button class="chip-btn" @click="go(1)">
                  {{ project }} <ArrowUpRight />
                </button>
              </div>
              <div v-if="projectShares.length" class="dist-block">
                <div class="dist-bar" role="presentation">
                  <div
                    v-for="s in projectShares"
                    :key="s.name"
                    class="dist-seg"
                    :class="s.tone"
                    :style="{ flexGrow: Math.max(s.notes, 1) }"
                    :title="`${s.name}: ${s.notes} (${s.pct}%)`"
                  ></div>
                </div>
                <div class="dist-legend">
                  <button
                    v-for="s in projectShares"
                    :key="s.name"
                    type="button"
                    class="dist-item"
                    @click="go(0, s.name)"
                  >
                    <span class="dist-swatch" :class="s.tone"></span>
                    <span>{{ s.name }}</span>
                    <span class="num">{{ s.notes }}</span>
                  </button>
                </div>
              </div>
              <div v-if="loadingList && !rows.length" class="skeleton-list" aria-busy="true">
                <div v-for="n in 4" :key="n" class="skeleton-row">
                  <div class="skeleton-bar w60"></div>
                  <div class="skeleton-bar w40"></div>
                </div>
              </div>
              <template v-else-if="rows.length">
                <button
                  class="item"
                  v-for="r in rows.slice(0, 7)"
                  :key="r.file_path"
                  @click="open(r)"
                >
                  <FileText />
                  <div>
                    <strong>{{ r.title }}</strong>
                    <p>{{ r.file_path }}</p>
                  </div>
                  <time>{{ time(r.updated_at) }}</time>
                </button>
              </template>
              <div class="empty" v-else>
                <Inbox />
                <p>{{ t("overview.emptyNotes") }}</p>
              </div>
            </div>
            <div class="stack">
              <div class="card">
                <div class="row cap">
                  <h2>{{ t("overview.service") }}</h2>
                </div>
                <div class="details">
                  <div v-for="[k, v] in serviceRows" :key="k">
                    <span>{{ k }}</span><strong>{{ v }}</strong>
                  </div>
                </div>
              </div>

              <div class="card">
                <div class="row cap">
                  <h2>{{ t("backup.title") }}</h2>
                </div>
                <div class="details" v-if="backup.configured && backup.valid">
                  <div>
                    <span>{{ t("backup.lastSuccess") }}</span>
                    <strong class="num">{{ time(backup.last_success_at) }}</strong>
                  </div>
                  <div>
                    <span>{{ t("backup.verify") }}</span>
                    <span v-if="backup.verified" class="status-dot">{{ t("backup.verified") }}</span>
                    <span v-else class="pill bad">{{ t("backup.verifyFailed") }}</span>
                  </div>
                  <div>
                    <span>{{ t("backup.coverage") }}</span>
                    <strong>{{ coverage }}</strong>
                  </div>
                  <div>
                    <span>{{ t("backup.revokedTokens") }}</span>
                    <strong class="num">{{ backup.revoked_tokens_count ?? t("app.empty") }}</strong>
                  </div>
                </div>
                <p class="detail-empty" v-else>
                  {{
                    backup.configured
                      ? backup.error || t("backup.badManifest")
                      : t("backup.notConfigured")
                  }}
                </p>
              </div>
            </div>
          </div>
        </template>

        <template v-if="tab === 1">
          <form class="search card" role="search" @submit.prevent="find()">
            <Search class="search-icon" /><input
              ref="searchInput"
              v-model="query"
              type="search"
              :aria-label="t('library.searchPlaceholder')"
              :placeholder="t('library.searchPlaceholder')"
              @search="!query && find()"
            />
            <kbd v-if="!query" class="kbd search-kbd hide-sm" aria-hidden="true">/</kbd>
            <select v-model="mode" :aria-label="t('library.searchMode')">
              <option value="hybrid">{{ t("library.hybrid") }}</option>
              <option value="vector">{{ t("library.vector") }}</option>
              <option value="text">{{ t("library.text") }}</option>
            </select>
            <button
              type="button"
              class="secondary sim-btn"
              :title="t('library.settings')"
              :aria-label="t('library.settings')"
              @click="searchSettingsOpen = true"
            >
              <SlidersHorizontal />
              <span class="hide-sm num">{{
                t("library.thresholdBtn", { sim: Number(searchSettings.min_similarity).toFixed(2) })
              }}</span>
            </button>
            <button class="primary" :disabled="busy">
              <Search class="only-sm" /><span class="hide-sm">{{
                t("library.search")
              }}</span>
            </button>
          </form>
          <div class="library card" :class="{ reading: note }">
            <div class="list">
              <div v-if="relaxedSearch && rows.length" class="row relaxed-bar">
                <span>{{ t("library.relaxedBanner", { sim: "0.05" }) }}</span>
                <div class="spacer"></div>
                <button class="chip-btn" type="button" @click="find(1)">
                  {{ t("library.restoreThreshold") }}
                </button>
              </div>
              <div v-if="loadingList && !rows.length" class="skeleton-list" aria-busy="true">
                <div v-for="n in 6" :key="n" class="skeleton-row">
                  <div class="skeleton-bar w80"></div>
                  <div class="skeleton-bar w60"></div>
                </div>
              </div>
              <template v-else-if="rows.length">
                <button
                  class="item"
                  v-for="(r, i) in rows"
                  :key="r.file_path || i"
                  :class="{ selected: note?.file_path === r.file_path }"
                  @click="open(r)"
                >
                  <FileText />
                  <div>
                    <strong>{{ r.title || r.file_path }}</strong>
                    <p>{{ r.file_path || r.permalink }}</p>
                  </div>
                  <time v-if="r.score != null">{{ Number(r.score).toFixed(2) }}</time>
                </button>
              </template>
              <div class="empty" v-else>
                <Inbox />
                <p>{{ t("library.noMatch") }}</p>
                <button
                  v-if="query.trim() && mode !== 'text' && !relaxedSearch"
                  class="secondary sm"
                  type="button"
                  :disabled="busy"
                  @click="findBelowThreshold"
                >
                  {{ t("library.showBelowThreshold") }}
                </button>
              </div>
              <div class="row pages" v-if="more || page > 1">
                <button
                  class="icon secondary"
                  :disabled="page === 1"
                  :aria-label="t('library.prev')"
                  @click="find(page - 1)"
                >
                  <ArrowLeft />
                </button>
                <span :aria-label="t('library.page', { n: page })">{{ page }}</span>
                <button
                  class="icon secondary"
                  :disabled="!more"
                  :aria-label="t('library.next')"
                  @click="find(page + 1)"
                >
                  <ArrowRight />
                </button>
              </div>
            </div>
            <article v-if="note">
              <div class="row tools">
                <button class="secondary only-mobile" @click="note = null">
                  <PanelLeft />{{ t("library.list") }}
                </button>
                <div class="spacer"></div>
                <button class="secondary" @click="openLinkModal(note, null)">
                  <Link2 />{{ t("library.link") }}
                </button>
                <button class="secondary" @click="edit(note)">
                  <Pencil />{{ t("library.edit") }}
                </button>
                <button class="secondary danger" @click="modal = 'delete'">
                  <Trash2 />{{ t("library.delete") }}
                </button>
              </div>
              <div class="reader-inner">
                <h2 class="note-title">{{ note.title }}</h2>
                <p class="note-path">{{ note.file_path }}</p>
                <div class="markdown" v-html="render(note.content)"></div>
              </div>
            </article>
            <div v-else class="empty reader-empty">
              <BookOpen />
              <p>{{ t("library.pick") }}</p>
            </div>
          </div>
        </template>

        <GraphView
          v-if="tab === 2"
          :project="project"
          :api="api"
          :refresh-token="graphVersion"
          @open-note="openByPath"
          @link-notes="({ source, target }) => openLinkModal(source, target)"
          @unlink-edge="unlinkEdge"
        />

        <template v-if="tab === 3">
          <div class="projects">
            <button
              class="card"
              v-for="p in data.projects"
              :key="p.name"
              @click="go(1, p.name)"
            >
              <div class="row proj-head">
                <h2 class="proj-name">{{ p.name }}</h2>
                <span v-if="p.default" class="tag-quiet">{{ t("projects.default") }}</span>
                <div class="spacer"></div>
                <ArrowUpRight class="go-icon" />
              </div>
              <p class="proj-count num">{{ t("projects.notes", { n: p.notes || 0 }) }}</p>
              <p class="proj-updated">{{ t("projects.updated", { time: time(p.updated) }) }}</p>
            </button>
          </div>
          <div class="card empty" v-if="!data.projects.length">
            <Folders />
            <p>{{ t("projects.empty") }}</p>
          </div>
        </template>

        <template v-if="tab === 4">
          <div class="row address card">
            <Globe class="address-icon" />
            <div class="address-text">
              <strong>Streamable HTTP</strong>
              <p>{{ address }}</p>
            </div>
            <div class="spacer"></div>
            <button class="secondary sm" @click="copy(address)">
              <Copy />{{ t("tokens.copy") }}
            </button>
          </div>
          <div v-if="legacyCount > 0" class="warn-banner row">
            <AlertTriangle />
            <span>{{ t("tokens.legacyWarn", { n: legacyCount }) }}</span>
          </div>
          <div class="card">
            <div class="table">
              <table>
                <thead>
                  <tr>
                    <th>{{ t("tokens.th.agent") }}</th>
                    <th>{{ t("tokens.th.scope") }}</th>
                    <th>{{ t("tokens.th.projects") }}</th>
                    <th>{{ t("tokens.th.status") }}</th>
                    <th class="num">{{ t("tokens.th.stats") }}</th>
                    <th class="num">{{ t("tokens.th.avg") }}</th>
                    <th>{{ t("tokens.th.expires") }}</th>
                    <th>{{ t("tokens.th.actions") }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="k in keys" :key="k.id">
                    <td>
                      <strong>{{ k.name }}</strong>
                      <span v-if="k.auth_type === 'oauth'" class="tag-quiet" style="margin-left: 6px">OAuth</span>
                      <p class="mono">{{ k.prefix }}…</p>
                    </td>
                    <td>{{ k.scope === "read" ? t("tokens.read") : t("tokens.write") }}</td>
                    <td>
                      <span v-if="k.legacy_all_projects" class="pill warn">{{
                        t("tokens.legacy")
                      }}</span>
                      <span v-else-if="k.project_mode === 'all'" class="tag-quiet">{{
                        t("tokens.allProjects")
                      }}</span>
                      <div v-else class="pills">
                        <span
                          v-for="pn in k.allowed_project_names"
                          :key="pn"
                          class="tag-quiet"
                          >{{ pn }}</span
                        >
                      </div>
                    </td>
                    <td>
                      <span v-if="!k.revoked && active(k)" class="status-dot">{{
                        t("tokens.active")
                      }}</span>
                      <span v-else class="pill muted">{{
                        k.revoked ? t("tokens.revoked") : t("tokens.expired")
                      }}</span>
                    </td>
                    <td class="num">
                      {{ k.stats?.ok ?? 0 }} /
                      <span :class="{ danger: (k.stats?.denied ?? 0) > 0 }">{{
                        k.stats?.denied ?? 0
                      }}</span>
                      / {{ k.stats?.upstream_error ?? 0 }}
                    </td>
                    <td class="num">
                      {{ k.stats?.avg_ms ? k.stats.avg_ms + " ms" : t("app.empty") }}
                    </td>
                    <td class="num">{{ time(k.expires) }}</td>
                    <td>
                      <div class="row key-actions">
                        <button
                          v-if="!k.revoked"
                          class="secondary sm"
                          type="button"
                          @click="openEditKey(k)"
                        >
                          {{
                            k.legacy_all_projects
                              ? t("tokens.upgrade")
                              : t("tokens.manage")
                          }}
                        </button>
                        <button
                          class="secondary danger sm"
                          v-if="active(k)"
                          type="button"
                          @click="
                            chosen = k;
                            modal = 'revoke';
                          "
                        >
                          {{ t("tokens.revoke") }}
                        </button>
                        <button
                          class="secondary danger sm"
                          v-if="k.revoked"
                          type="button"
                          @click="
                            chosen = k;
                            modal = 'purgeKey';
                          "
                        >
                          {{ t("tokens.purge") }}
                        </button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="empty" v-if="!keys.length">
              <KeyRound />
              <p>{{ t("tokens.empty") }}</p>
            </div>
          </div>

          <div class="card audit-card">
            <div class="row cap audit-head">
              <div class="row audit-title">
                <h2>{{ t("audit.title") }}</h2>
                <span
                  class="hint-wrap"
                  @mouseenter="auditTipOpen = true"
                  @mouseleave="auditTipOpen = false"
                >
                  <button
                    type="button"
                    class="hint-btn"
                    :aria-label="t('audit.protocolTipLabel')"
                    :aria-expanded="auditTipOpen"
                    @click="auditTipOpen = !auditTipOpen"
                    @focus="auditTipOpen = true"
                    @blur="auditTipOpen = false"
                  >
                    <CircleHelp aria-hidden="true" />
                  </button>
                  <span
                    role="tooltip"
                    class="tooltip below"
                    :class="{ open: auditTipOpen }"
                  >
                    {{ t("audit.protocolTip") }}
                  </span>
                </span>
              </div>
              <div class="row audit-tools">
                <select
                  v-model="auditAgent"
                  :aria-label="t('audit.agentFilter')"
                  @change="run(loadAudit)"
                >
                  <option value="">{{ t("audit.allAgents") }}</option>
                  <option v-for="k in keys" :key="k.id" :value="String(k.id)">
                    {{ k.name }} (#{{ k.id }})
                  </option>
                </select>
                <select
                  v-model="auditCategory"
                  :aria-label="t('audit.categoryFilter')"
                  @change="run(loadAudit)"
                >
                  <option value="">{{ t("audit.allCategories") }}</option>
                  <option value="tool">{{ t("audit.category.tool") }}</option>
                  <option value="protocol">{{ t("audit.category.protocol") }}</option>
                  <option value="denied">{{ t("audit.category.denied") }}</option>
                </select>
                <select
                  v-model="auditOutcome"
                  :aria-label="t('audit.outcomeFilter')"
                  @change="run(loadAudit)"
                >
                  <option value="">{{ t("audit.allOutcomes") }}</option>
                  <option value="ok">{{ t("audit.outcome.ok") }}</option>
                  <option value="denied">{{ t("audit.outcome.denied") }}</option>
                  <option value="upstream_error">
                    {{ t("audit.outcome.upstream_error") }}
                  </option>
                </select>
                <button class="secondary sm" @click="exportAudit('csv')">
                  <Download />CSV
                </button>
                <button class="secondary sm" @click="exportAudit('json')">
                  <Download />JSON
                </button>
              </div>
            </div>
            <div v-if="loadingAudit && !auditRows.length" class="skeleton-list" aria-busy="true">
              <div v-for="n in 4" :key="n" class="skeleton-row">
                <div class="skeleton-bar w80"></div>
              </div>
            </div>
            <div v-else class="table">
              <table>
                <thead>
                  <tr>
                    <th>{{ t("audit.th.time") }}</th>
                    <th>{{ t("audit.th.agent") }}</th>
                    <th>{{ t("audit.th.category") }}</th>
                    <th>{{ t("audit.th.tool") }}</th>
                    <th>{{ t("audit.th.project") }}</th>
                    <th>{{ t("audit.th.outcome") }}</th>
                    <th>{{ t("audit.th.reason") }}</th>
                    <th class="num">{{ t("audit.th.duration") }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="a in auditRows" :key="a.id">
                    <td class="num">{{ time(a.ts) }}</td>
                    <td>{{ a.agent_name || "#" + (a.agent_id ?? "—") }}</td>
                    <td>
                      <span v-if="a.category === 'denied'" class="pill bad">{{
                        t("audit.category.denied")
                      }}</span>
                      <span v-else>{{
                        te(
                          "audit.category." + (a.category || "tool"),
                          t("audit.category.tool"),
                        )
                      }}</span>
                    </td>
                    <td><code>{{ a.tool }}</code></td>
                    <td>{{ a.project || t("app.empty") }}</td>
                    <td>
                      <span
                        v-if="a.outcome !== 'ok'"
                        :class="['pill', outcomeClass(a.outcome)]"
                        >{{
                          te(
                            "audit.outcome." + a.outcome,
                            t("audit.outcome.upstream_error"),
                          )
                        }}</span
                      >
                      <span v-else>{{ t("audit.outcome.ok") }}</span>
                    </td>
                    <td>{{ a.reason || t("app.empty") }}</td>
                    <td class="num">{{ a.duration_ms }} ms</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="empty" v-if="!loadingAudit && !auditRows.length">
              <Inbox />
              <p>{{ t("audit.empty") }}</p>
            </div>
            <details class="prune-details">
              <summary>{{ t("audit.retentionToggle") }}</summary>
              <div class="row prune-bar">
                <label class="inline" for="mh-retention">{{ t("audit.retention") }}</label>
                <input
                  id="mh-retention"
                  class="retention"
                  type="number"
                  min="1"
                  max="365"
                  v-model.number="retentionDays"
                />
                <button class="secondary sm" @click="pruneAudit" :disabled="busy">
                  {{ t("audit.prune") }}
                </button>
              </div>
            </details>
          </div>
        </template>
        </div>
      </section>
    </main>

    <div class="shade" v-if="modal" @keydown="onModalKey">
      <div
        class="dialog card"
        :class="{ wide: modal === 'edit' }"
        role="dialog"
        aria-modal="true"
        aria-labelledby="mh-dialog-title"
      >
        <div class="row dialog-head">
          <h2 id="mh-dialog-title">{{ modalTitle }}</h2>
          <div class="spacer"></div>
          <button
            class="icon"
            :title="t('app.close')"
            :aria-label="t('app.close')"
            type="button"
            :disabled="busy"
            @click="close"
          >
            <X />
          </button>
        </div>
        <form v-if="modal === 'edit'" @submit.prevent="save">
          <div class="row fields" v-if="!draft.checksum">
            <label
              >{{ t("modal.title")
              }}<input required v-model="draft.title" :placeholder="t('modal.titlePh')"
            /></label>
            <label
              >{{ t("modal.path")
              }}<input required v-model="draft.path" placeholder="notes/example.md"
            /></label>
          </div>
          <p v-else class="dialog-note">{{ t("modal.editHint", { path: draft.path }) }}</p>
          <div class="editor">
            <textarea
              required
              v-model="draft.content"
              :aria-label="t('modal.contentPh')"
              :placeholder="t('modal.contentPh')"
            ></textarea>
            <div class="markdown" v-html="render(draft.content)"></div>
          </div>
          <div class="dialog-actions">
            <button class="primary" :disabled="busy">
              <Check />{{ t("modal.save") }}
            </button>
          </div>
        </form>
        <form
          v-else-if="modal === 'key' || modal === 'project'"
          @submit.prevent="create"
        >
          <label
            >{{ modal === "key" ? t("modal.agentName") : t("modal.projectName")
            }}<input
              required
              v-model="name"
              :pattern="modal === 'project' ? '[a-z][a-z0-9\\x2d]{0,47}' : undefined"
              :placeholder="modal === 'key' ? t('modal.agentPh') : t('modal.projectPh')"
          /></label>
          <template v-if="modal === 'key'">
            <label
              >{{ t("modal.scope") }}<select v-model="scope">
                <option value="read">{{ t("tokens.read") }}</option>
                <option value="write">{{ t("tokens.write") }}</option>
              </select></label
            >
            <label
              >{{ t("modal.projectScope") }}<select v-model="projectMode">
                <option value="scoped">{{ t("modal.scoped") }}</option>
                <option value="all">{{ t("tokens.allProjects") }}</option>
              </select></label
            >
            <fieldset v-if="projectMode === 'scoped'" class="check-list">
              <legend>{{ t("modal.pickProjects") }}</legend>
              <label class="check-item" v-for="p in data.projects" :key="p.name">
                <input type="checkbox" :value="p.external_id" v-model="selectedProjects" />
                <span>{{ p.name }}</span>
              </label>
            </fieldset>
            <label
              >{{ t("modal.days")
              }}<input type="number" min="1" max="365" required v-model.number="days"
            /></label>
          </template>
          <div class="dialog-actions">
            <button class="primary" :disabled="busy">{{ t("modal.confirmCreate") }}</button>
          </div>
        </form>
        <template v-else-if="modal === 'secret'">
          <p class="dialog-note">{{ t("modal.secretHint") }}</p>
          <code class="secret">{{ secret }}</code>
          <div class="dialog-actions">
            <button class="primary" @click="copy(secret)">
              <Copy />{{ t("modal.copyToken") }}
            </button>
          </div>
        </template>
        <form v-else-if="modal === 'password'" @submit.prevent="updatePassword">
          <p class="dialog-note">{{ t("modal.newPwHint") }}</p>
          <label
            >{{ t("modal.currentPw")
            }}<input
              type="password"
              autocomplete="current-password"
              required
              v-model="pwForm.current"
          /></label>
          <label
            >{{ t("modal.newPw")
            }}<input
              type="password"
              autocomplete="new-password"
              minlength="12"
              maxlength="256"
              required
              v-model="pwForm.next"
          /></label>
          <label
            >{{ t("modal.confirmPw")
            }}<input
              type="password"
              autocomplete="new-password"
              minlength="12"
              maxlength="256"
              required
              v-model="pwForm.confirm"
          /></label>
          <div class="dialog-actions">
            <button class="secondary" type="button" :disabled="busy" @click="close">
              {{ t("app.close") }}
            </button>
            <button class="primary" :disabled="busy">
              <LockKeyhole />{{ t("modal.savePassword") }}
            </button>
          </div>
        </form>
        <form v-else-if="modal === 'editKey'" @submit.prevent="saveKeyChanges">
          <p v-if="editKeyForm.legacy" class="dialog-note">
            {{ t("modal.legacyUpgradeHint") }}
          </p>
          <label
            >{{ t("modal.agentName")
            }}<input required v-model="editKeyForm.name" maxlength="64"
          /></label>
          <label
            >{{ t("modal.scope")
            }}<select v-model="editKeyForm.scope">
              <option value="read">{{ t("tokens.read") }}</option>
              <option value="write">{{ t("tokens.write") }}</option>
            </select></label
          >
          <label
            >{{ t("modal.projectScope")
            }}<select v-model="editKeyForm.project_mode">
              <option value="scoped">{{ t("modal.scoped") }}</option>
              <option value="all">{{ t("tokens.allProjects") }}</option>
            </select></label
          >
          <fieldset
            v-if="editKeyForm.project_mode === 'scoped'"
            class="check-list"
          >
            <legend>{{ t("modal.pickProjects") }}</legend>
            <label class="check-item" v-for="p in data.projects" :key="p.name">
              <input
                type="checkbox"
                :value="p.external_id"
                v-model="editKeyForm.allowed_projects"
              />
              <span>{{ p.name }}</span>
            </label>
          </fieldset>
          <label
            >{{ t("modal.extendDays")
            }}<input
              type="number"
              min="0"
              max="365"
              v-model.number="editKeyForm.extend_days"
          /></label>
          <div class="row extend-presets">
            <button
              v-for="d in [30, 90, 180]"
              :key="d"
              type="button"
              class="preset-btn"
              :class="{ on: editKeyForm.extend_days === d }"
              @click="editKeyForm.extend_days = d"
            >
              +{{ d }}d
            </button>
          </div>
          <p class="sim-hint">
            {{ t("modal.currentExpiry", { time: time(editKeyForm.expires) }) }}
            <template v-if="previewNewExpiry">
              · {{ t("modal.newExpiry", { time: previewNewExpiry }) }}
            </template>
          </p>
          <label class="check-item link-bi">
            <input type="checkbox" v-model="editKeyForm.rotate" />
            <span>{{ t("modal.rotateSecret") }}</span>
          </label>
          <div class="dialog-actions">
            <button
              class="secondary"
              type="button"
              :disabled="busy"
              @click="close"
            >
              {{ t("app.close") }}
            </button>
            <button class="primary" :disabled="busy">
              <Check />{{ t("modal.saveTokenChanges") }}
            </button>
          </div>
        </form>
        <template v-else-if="modal === 'purgeKey'">
          <p class="dialog-note">
            {{ t("modal.confirmPurge", { name: chosen.name }) }}
          </p>
          <div class="dialog-actions">
            <button
              class="secondary"
              type="button"
              :disabled="busy"
              @click="close"
            >
              {{ t("app.close") }}
            </button>
            <button class="critical" :disabled="busy" @click="purgeKey">
              {{ t("modal.doPurge") }}
            </button>
          </div>
        </template>
        <template v-else>
          <p class="dialog-note">
            {{
              modal === "delete"
                ? t("modal.confirmDelete", { name: note.file_path })
                : t("modal.confirmRevoke", { name: chosen.name })
            }}
          </p>
          <div class="dialog-actions">
            <button class="secondary" type="button" :disabled="busy" @click="close">
              {{ t("app.close") }}
            </button>
            <button
              class="critical"
              :disabled="busy"
              @click="modal === 'delete' ? remove() : revoke()"
            >
              {{ modal === "delete" ? t("modal.doDelete") : t("modal.doRevoke") }}
            </button>
          </div>
        </template>
        <div v-if="error" class="err" role="alert"><AlertTriangle />{{ error }}</div>
      </div>
    </div>
  </template>
  <SearchSettingsModal
    :open="searchSettingsOpen"
    :settings="searchSettings"
    :api="api"
    @close="searchSettingsOpen = false"
    @saved="onSearchSettingsSaved"
    @copy="copy"
  />
  <LinkModal
    :open="linkState.open"
    :project="project"
    :source="linkState.source"
    :initial-target="linkState.target"
    :api="api"
    @close="closeLinkModal"
    @changed="onLinkChanged"
  />
  <div v-if="toast" class="toast" role="status"><ShieldCheck />{{ toast }}</div>
</template>
