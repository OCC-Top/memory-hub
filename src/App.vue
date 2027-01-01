<script setup>
import { ref, computed, onMounted, defineAsyncComponent } from "vue";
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
  Activity,
  Database,
  Binary,
  RefreshCw,
  ChevronRight,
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
  LockKeyhole,
  Download,
  HardDrive,
  AlertTriangle,
} from "@lucide/vue";
import MarkdownIt from "markdown-it";
import DOMPurify from "dompurify";
const GraphView = defineAsyncComponent(() => import("./GraphView.vue"));

const md = new MarkdownIt({ html: false, breaks: true });
const nav = [
  ["概览", LayoutDashboard],
  ["记忆库", BookOpen],
  ["图谱", Share2],
  ["项目", Folders],
  ["访问令牌", KeyRound],
];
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
  chosen = ref(null);

const render = (t) =>
  DOMPurify.sanitize(
    md.render(t.replace(/^---\r?\n[\s\S]*?\r?\n---(\r?\n|$)/, "")),
    { FORBID_TAGS: ["img", "style", "form", "input"], FORBID_ATTR: ["style"] },
  );
const time = (v) =>
  v
    ? new Date(typeof v === "number" ? v * 1000 : v).toLocaleString("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";
const active = (k) => !k.revoked && k.expires > Date.now() / 1000;
const address = location.origin + "/mcp";
const stats = computed(() => [
  [
    "全部笔记",
    data.value.projects.reduce((s, p) => s + (p.notes || 0), 0),
    FileText,
    1,
  ],
  ["向量分块", data.value.db.vectors, Binary, 1],
  ["项目", data.value.projects.length, Folders, 3],
  ["有效令牌", keys.value.filter(active).length, KeyRound, 4],
]);
const legacyCount = computed(
  () => keys.value.filter((k) => active(k) && k.legacy_all_projects).length,
);

let timeout;
function notify(t) {
  toast.value = t;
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
    throw Error(typeof j.detail === "string" ? j.detail : "请检查输入");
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
  error.value = "";
}
async function list() {
  const q = query.value.trim(),
    p = { project: project.value, page: page.value };
  const r = await api(
    (q ? "search?" : "notes?") +
      new URLSearchParams(q ? { ...p, q, mode: mode.value } : p),
  );
  rows.value = r.rows;
  more.value = r.more;
  note.value = null;
}
async function loadAudit() {
  const params = new URLSearchParams({ limit: "80" });
  if (auditAgent.value) params.set("agent_id", auditAgent.value);
  if (auditOutcome.value) params.set("outcome", auditOutcome.value);
  const res = await api("audit?" + params);
  auditRows.value = res.rows;
  retentionDays.value = res.retention_days;
}
async function refresh() {
  const s = await api("status");
  data.value = s;
  if (!s.projects.find((p) => p.name === project.value))
    project.value = s.projects[0]?.name || "main";
  keys.value = await api("keys");
  backup.value = await api("backup");
  if (tab.value === 4) await loadAudit();
  await list();
  logged.value = true;
}
onMounted(() =>
  run(async () => {
    try {
      await refresh();
    } catch (e) {
      if (logged.value !== false) throw e;
    }
  }),
);
function login() {
  run(async () => {
    await api("login", { password: pw.value });
    pw.value = "";
    await refresh();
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
    page.value = 1;
    rows.value = [];
    note.value = null;
    await refresh();
  });
}
function find(n = 1) {
  run(async () => {
    page.value = n;
    await list();
  });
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
    if (!d.checksum && !d.title?.trim()) throw Error("请输入笔记标题");
    const saved = await api("write", { ...d, path, project: project.value });
    close();
    notify("笔记已保存");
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
    notify("笔记已删除");
    note.value = null;
    await refresh();
  });
}
function create() {
  run(async () => {
    if (modal.value === "project") {
      await api("projects", { name: name.value });
      close();
      notify("项目已创建");
      await refresh();
    } else {
      if (projectMode.value === "scoped" && !selectedProjects.value.length) {
        throw Error("限定项目模式下请至少选择一个项目");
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
    notify("令牌已撤销");
    keys.value = await api("keys");
  });
}
function pruneAudit() {
  run(async () => {
    const res = await api("audit/prune", {
      days: retentionDays.value,
      save_default: true,
    });
    notify(`已清理 ${res.deleted} 条过期审计日志`);
    await loadAudit();
  });
}
function exportAudit(format) {
  const params = new URLSearchParams({ format });
  if (auditAgent.value) params.set("agent_id", auditAgent.value);
  if (auditOutcome.value) params.set("outcome", auditOutcome.value);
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
    notify("已复制");
  } catch {
    error.value = "请选中内容手动复制";
  }
}
</script>

<template>
  <div class="login" v-if="logged === false">
    <form class="card" @submit.prevent="login">
      <div class="brand"><Layers /> Memory Hub</div>
      <h1>登录记忆中心</h1>
      <p>管理你的知识库与 Agent 访问权限</p>
      <label
        >管理密码<input
          type="password"
          v-model="pw"
          autocomplete="current-password"
          placeholder="输入管理密码"
          required
      /></label>
      <button class="primary" :disabled="busy">
        <LockKeyhole />{{ busy ? "连接中…" : "登录" }}
      </button>
      <p class="err" v-if="error">{{ error }}</p>
    </form>
  </div>
  <div v-else-if="logged === null" class="login">正在连接 Memory Hub…</div>
  <template v-else>
    <div v-if="mobile" class="shade" @click="mobile = false"></div>
    <aside :class="{ shown: mobile }">
      <div class="brand"><Layers />Memory Hub</div>
      <small>工作空间</small>
      <button
        v-for="([label, icon], i) in nav"
        :key="label"
        :class="{ active: tab === i }"
        @click="go(i)"
      >
        <component :is="icon" />{{ label }}
      </button>
      <div class="spacer"></div>
      <div class="foot"><i></i> Basic Memory <span>在线</span></div>
      <button @click="logout"><LogOut />退出登录</button>
    </aside>
    <main>
      <header>
        <button class="menu" @click="mobile = true"><Menu /></button>记忆中心
        <ChevronRight /> <strong>{{ nav[tab][0] }}</strong>
        <div class="spacer"></div>
        <button class="icon" title="刷新" @click="run(refresh)">
          <RefreshCw :class="{ spin: busy }" />
        </button>
        <select
          aria-label="当前项目"
          :value="project"
          :disabled="busy"
          @change="go(tab, $event.target.value)"
        >
          <option v-for="p in data.projects" :key="p.name">{{ p.name }}</option>
        </select>
      </header>
      <section>
        <div class="row heading">
          <div>
            <h1>
              {{
                ["工作空间概览", "记忆库", "知识图谱", "项目管理", "访问令牌"][
                  tab
                ]
              }}
            </h1>
            <p>
              {{
                [
                  "全部项目的存储、备份与访问概况",
                  project + " · 搜索和编辑 Markdown 笔记",
                  project + " · 按需展开笔记关联、孤立节点与断链",
                  "按主题组织记忆，点击项目进入记忆库",
                  "为每个 Agent 分配项目级权限并审计调用记录",
                ][tab]
              }}
            </p>
          </div>
          <button class="primary" :disabled="busy" @click="add">
            <Plus />{{
              ["新建笔记", "新建笔记", "新建笔记", "新建项目", "创建令牌"][tab]
            }}
          </button>
        </div>
        <div v-if="error && !modal" class="err">{{ error }}</div>

        <template v-if="tab === 0">
          <div class="stats">
            <button
              v-for="[label, v, icon, i] in stats"
              :key="label"
              class="card"
              @click="go(i)"
            >
              <div class="row"><component :is="icon" />{{ label }}</div>
              <b>{{ v }}</b>
            </button>
          </div>
          <div class="overview">
            <div class="card">
              <div class="row cap">
                <h2>最近更新</h2>
                <button @click="go(1)">{{ project }} <ArrowUpRight /></button>
              </div>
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
              <p class="empty" v-if="!rows.length">当前项目还没有笔记</p>
            </div>
            <div class="stack">
              <div class="card">
                <div class="row cap">
                  <h2>服务状态</h2>
                  <Activity />
                </div>
                <div class="details">
                  <div
                    v-for="[k, v] in [
                      ['Basic Memory', 'MCP 已连接'],
                      ['PostgreSQL', (data.db.pg || '').split(' ')[0]],
                      ['pgvector', data.db.vector],
                      ['向量维度', data.db.dimensions || '等待索引'],
                      [
                        '数据库大小',
                        ((data.db.bytes || 0) / 1048576).toFixed(1) + ' MB',
                      ],
                    ]"
                    :key="k"
                  >
                    <span>{{ k }}</span
                    ><strong>{{ v }}</strong>
                  </div>
                </div>
                <div class="tip">
                  <Database />数据来自 PostgreSQL 只读查询。笔记编辑通过 Basic
                  Memory 同步。
                </div>
              </div>

              <div class="card">
                <div class="row cap">
                  <h2>备份与恢复状态</h2>
                  <HardDrive />
                </div>
                <div class="details" v-if="backup.configured && backup.valid">
                  <div>
                    <span>最近成功</span>
                    <strong>{{ time(backup.last_success_at) }}</strong>
                  </div>
                  <div>
                    <span>校验结果</span>
                    <span :class="['pill', backup.verified ? '' : 'bad']">{{
                      backup.verified ? "校验通过" : "校验异常"
                    }}</span>
                  </div>
                  <div>
                    <span>覆盖范围</span>
                    <strong>{{ (backup.coverage || []).join("、") || "—" }}</strong>
                  </div>
                  <div>
                    <span>已撤销令牌</span>
                    <strong>{{ backup.revoked_tokens_count ?? "—" }}</strong>
                  </div>
                </div>
                <div class="tip" v-else>
                  <HardDrive />{{
                    backup.configured
                      ? backup.error || "备份清单格式异常"
                      : "尚未挂载只读备份状态清单。由独立受限任务运行 scripts/backup_hub.py 生成，容器无需宿主机权限。"
                  }}
                </div>
              </div>
            </div>
          </div>
        </template>

        <template v-if="tab === 1">
          <form class="search card" @submit.prevent="find()">
            <Search /><input
              v-model="query"
              type="search"
              placeholder="搜索当前项目…"
              @search="!query && find()"
            />
            <select v-model="mode" aria-label="检索方式">
              <option value="hybrid">混合检索</option>
              <option value="vector">语义检索</option>
              <option value="text">全文搜索</option>
            </select>
            <button class="primary" :disabled="busy">搜索</button>
          </form>
          <div class="library card" :class="{ reading: note }">
            <div class="list">
              <button
                class="item"
                v-for="(r, i) in rows"
                :key="i"
                :class="{ selected: note?.file_path === r.file_path }"
                @click="open(r)"
              >
                <FileText />
                <div>
                  <strong>{{ r.title || r.file_path }}</strong>
                  <p>{{ r.file_path || r.permalink }}</p>
                </div>
                <time v-if="r.score != null">{{
                  Number(r.score).toFixed(2)
                }}</time>
              </button>
              <p class="empty" v-if="!rows.length">没有匹配的笔记</p>
              <div class="row pages" v-if="more || page > 1">
                <button :disabled="page === 1" @click="find(page - 1)">
                  <ArrowLeft /></button
                >{{ page
                }}<button :disabled="!more" @click="find(page + 1)">
                  <ArrowRight />
                </button>
              </div>
            </div>
            <article v-if="note">
              <div class="row tools">
                <button @click="note = null"><PanelLeft />列表</button>
                <div class="spacer"></div>
                <button @click="edit(note)"><Pencil />编辑</button
                ><button class="danger" @click="modal = 'delete'">
                  <Trash2 />删除
                </button>
              </div>
              <h1>{{ note.title }}</h1>
              <p>{{ note.file_path }}</p>
              <div class="markdown" v-html="render(note.content)"></div>
            </article>
            <div v-else class="empty">
              <BookOpen />
              <p>选择一篇笔记开始阅读</p>
            </div>
          </div>
        </template>

        <GraphView
          v-if="tab === 2"
          :project="project"
          :api="api"
          @open-note="openByPath"
        />

        <div class="projects" v-if="tab === 3">
          <button
            class="card"
            v-for="p in data.projects"
            :key="p.name"
            @click="go(1, p.name)"
          >
            <div class="row">
              <Folders /><strong>{{ p.name }}</strong
              ><span v-if="p.default" class="pill">默认</span>
              <div class="spacer"></div>
              <ArrowUpRight />
            </div>
            <h2>{{ p.notes || 0 }} 篇笔记</h2>
            <p>最近更新 {{ time(p.updated) }}</p>
          </button>
        </div>

        <template v-if="tab === 4">
          <div class="row address card">
            <Globe />
            <div>
              <strong>Streamable HTTP</strong>
              <p>{{ address }}</p>
            </div>
            <div class="spacer"></div>
            <button @click="copy(address)"><Copy />复制</button>
          </div>
          <div v-if="legacyCount > 0" class="warn-banner row">
            <AlertTriangle />
            当前有 {{ legacyCount }} 枚 V1.0 旧令牌默认覆盖全部项目，建议逐步替换为按项目授权的新令牌后再撤销旧令牌。
          </div>
          <p class="notice">
            使用 Bearer 认证，新令牌默认按项目隔离。这里只管理此入口签发的令牌，已有
            MCP 连接保持独立。
          </p>
          <div class="card table">
            <table>
              <thead>
                <tr>
                  <th>Agent / 前缀</th>
                  <th>权限</th>
                  <th>项目范围</th>
                  <th>状态</th>
                  <th>调用统计（成/拒/错）</th>
                  <th>均值耗时</th>
                  <th>到期时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="k in keys" :key="k.id">
                  <td>
                    <strong>{{ k.name }}</strong>
                    <p>{{ k.prefix }}…</p>
                  </td>
                  <td>{{ k.scope === "read" ? "只读" : "读写及删除" }}</td>
                  <td>
                    <span v-if="k.legacy_all_projects" class="pill warn"
                      >旧版全部项目 · 建议迁移</span
                    >
                    <span v-else-if="k.project_mode === 'all'" class="pill"
                      >全部项目</span
                    >
                    <div v-else class="pills">
                      <span
                        v-for="pn in k.allowed_project_names"
                        :key="pn"
                        class="pill"
                        >{{ pn }}</span
                      >
                    </div>
                  </td>
                  <td>
                    <span :class="{ pill: active(k) }">{{
                      k.revoked ? "已撤销" : active(k) ? "有效" : "过期"
                    }}</span>
                  </td>
                  <td>
                    {{ k.stats?.ok ?? 0 }} /
                    <span class="danger">{{ k.stats?.denied ?? 0 }}</span> /
                    {{ k.stats?.upstream_error ?? 0 }}
                  </td>
                  <td>{{ k.stats?.avg_ms ? k.stats.avg_ms + " ms" : "—" }}</td>
                  <td>{{ time(k.expires) }}</td>
                  <td>
                    <button
                      class="danger"
                      v-if="active(k)"
                      @click="
                        chosen = k;
                        modal = 'revoke';
                      "
                    >
                      撤销
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
            <p class="empty" v-if="!keys.length">
              暂无令牌。创建后仅显示一次完整密钥。
            </p>
          </div>

          <div class="card audit-card">
            <div class="row cap audit-head">
              <div>
                <h2>审计日志</h2>
                <p>仅记录元数据，不含请求正文、认证头、凭据或笔记内容</p>
              </div>
              <div class="spacer"></div>
              <select v-model="auditAgent" @change="run(loadAudit)">
                <option value="">全部 Agent</option>
                <option v-for="k in keys" :key="k.id" :value="String(k.id)">
                  {{ k.name }} (#{{ k.id }})
                </option>
              </select>
              <select v-model="auditOutcome" @change="run(loadAudit)">
                <option value="">全部结果</option>
                <option value="ok">成功</option>
                <option value="denied">拒绝</option>
                <option value="upstream_error">上游失败</option>
              </select>
              <button @click="exportAudit('csv')"><Download />CSV</button>
              <button @click="exportAudit('json')"><Download />JSON</button>
            </div>
            <div class="row prune-bar">
              <span>保留天数</span>
              <input
                type="number"
                min="1"
                max="365"
                v-model.number="retentionDays"
                style="width: 82px"
              />
              <button @click="pruneAudit" :disabled="busy">保存并清理过期日志</button>
            </div>
            <div class="table">
              <table>
                <thead>
                  <tr>
                    <th>时间</th>
                    <th>Agent</th>
                    <th>工具</th>
                    <th>项目</th>
                    <th>结果</th>
                    <th>原因</th>
                    <th>耗时</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="a in auditRows" :key="a.id">
                    <td>{{ time(a.ts) }}</td>
                    <td>{{ a.agent_name || "#" + (a.agent_id ?? "—") }}</td>
                    <td><code>{{ a.tool }}</code></td>
                    <td>{{ a.project || "—" }}</td>
                    <td>
                      <span
                        :class="[
                          'pill',
                          a.outcome === 'ok'
                            ? ''
                            : a.outcome === 'denied'
                              ? 'bad'
                              : 'warn',
                        ]"
                        >{{
                          a.outcome === "ok"
                            ? "成功"
                            : a.outcome === "denied"
                              ? "拒绝"
                              : "上游失败"
                        }}</span
                      >
                    </td>
                    <td>{{ a.reason || "—" }}</td>
                    <td>{{ a.duration_ms }} ms</td>
                  </tr>
                </tbody>
              </table>
              <p class="empty" v-if="!auditRows.length">暂无审计记录</p>
            </div>
          </div>
        </template>
      </section>
    </main>

    <div class="shade" v-if="modal">
      <div
        class="dialog card"
        :class="{ wide: modal === 'edit' }"
        role="dialog"
        aria-modal="true"
      >
        <div class="row">
          <h2>
            {{
              {
                edit: draft.checksum ? "编辑笔记" : "新建笔记",
                delete: "删除笔记",
                revoke: "撤销令牌",
                key: "创建令牌",
                project: "新建项目",
                secret: "请保存新令牌",
              }[modal]
            }}
          </h2>
          <div class="spacer"></div>
          <button title="关闭" type="button" :disabled="busy" @click="close">
            <X />
          </button>
        </div>
        <form v-if="modal === 'edit'" @submit.prevent="save">
          <div class="row fields" v-if="!draft.checksum">
            <label
              >标题<input
                required
                v-model="draft.title"
                placeholder="笔记标题" /></label
            ><label
              >文件路径<input
                required
                v-model="draft.path"
                placeholder="notes/example.md"
            /></label>
          </div>
          <p v-else>{{ draft.path }} · 编辑原始 Markdown 时请保留顶部元数据</p>
          <div class="editor">
            <textarea
              required
              v-model="draft.content"
              placeholder="写下 Markdown 内容…"
            ></textarea>
            <div class="markdown" v-html="render(draft.content)"></div>
          </div>
          <button class="primary" :disabled="busy"><Check />保存笔记</button>
        </form>
        <form
          v-else-if="modal === 'key' || modal === 'project'"
          @submit.prevent="create"
        >
          <label
            >{{ modal === "key" ? "Agent 名称" : "项目名称"
            }}<input
              required
              v-model="name"
              :pattern="
                modal === 'project' ? '[a-z][a-z0-9\\x2d]{0,47}' : undefined
              "
              :placeholder="
                modal === 'key'
                  ? '例如 Claude Code'
                  : '小写字母开头，可含数字和连字符'
              "
          /></label>
          <template v-if="modal === 'key'">
            <label
              >权限<select v-model="scope">
                <option value="read">只读</option>
                <option value="write">读写及删除</option>
              </select></label
            >
            <label
              >项目授权范围<select v-model="projectMode">
                <option value="scoped">限定指定项目（推荐）</option>
                <option value="all">全部项目</option>
              </select></label
            >
            <div v-if="projectMode === 'scoped'" class="check-list">
              <small>选择允许访问的项目</small>
              <label
                class="check-item"
                v-for="p in data.projects"
                :key="p.name"
              >
                <input
                  type="checkbox"
                  :value="p.external_id"
                  v-model="selectedProjects"
                />
                <span>{{ p.name }}</span>
              </label>
            </div>
            <label
              >有效天数（1–365）<input
                type="number"
                min="1"
                max="365"
                required
                v-model.number="days"
            /></label>
          </template>
          <button class="primary" :disabled="busy">确认创建</button>
        </form>
        <template v-else-if="modal === 'secret'">
          <p>关闭后无法再次查看。请存入凭据管理器。</p>
          <code>{{ secret }}</code>
          <button class="primary" @click="copy(secret)">
            <Copy />复制令牌
          </button>
        </template>
        <template v-else>
          <p>
            确定{{
              modal === "delete"
                ? "删除「" + note.file_path + "」"
                : "撤销「" + chosen.name + "」的访问权限"
            }}？此操作无法撤销。
          </p>
          <button
            class="critical"
            :disabled="busy"
            @click="modal === 'delete' ? remove() : revoke()"
          >
            确认{{ modal === "delete" ? "删除" : "撤销" }}
          </button>
        </template>
        <div v-if="error" class="err">{{ error }}</div>
      </div>
    </div>
  </template>
  <div v-if="toast" class="toast"><ShieldCheck />{{ toast }}</div>
</template>
