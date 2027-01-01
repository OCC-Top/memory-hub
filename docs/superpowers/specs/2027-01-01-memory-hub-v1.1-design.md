# Memory Hub V1.1 设计文档

**日期**：2027-01-01  
**范围**：按 [docs/DEVELOPMENT.md](../../DEVELOPMENT.md) 完成 V1.1 的全部四个里程碑：项目级授权、审计与 Agent 统计、知识图谱、备份与恢复。  
**约束**：保持 V1.0 安全边界（单管理员 HTTPS 会话、只读 PostgreSQL 角色、容器只读根文件系统且无宿主机管理权限、不引入额外大模型、公开仓库不含内网拓扑或凭据）。

---

## 1. 目标与非目标

### 目标
1. **项目级授权**：令牌可限定到一个或多个稳定项目标识（`project.external_id`），在 MCP 代理层拦截跨项目读取、写入、搜索、移动和删除；兼容 V1.0 旧令牌（默认保留全部项目并在界面标出权限差异，支持平滑迁移）。
2. **审计与 Agent 统计**：记录每次 MCP 工具调用的时间、令牌内部编号、工具名、项目标识、结果分类（`ok` / `denied` / `upstream_error`）与耗时，提供按令牌汇总统计、筛选、脱敏导出以及保留期清理。
3. **知识图谱**：引入 Cytoscape.js，按当前项目按需加载与一跳展开节点，区分双向链接、孤立笔记与断链，点击实存节点打开原笔记，严格限制单次加载节点数。
4. **备份与恢复**：提供独立于网页容器的受限备份/校验/恢复脚本及只读状态清单，控制台仅展示最近成功时间、校验结果与覆盖范围；恢复状态库时强制保留或合并已撤销令牌记录，防止旧快照复活已撤销令牌。

### 非目标
- 不实现 V2.0 的版本历史、重复检测、合并建议与过期清理。
- 不给网页容器挂载 Docker socket、宿主机管理凭据或直接执行宿主机命令。
- 不引入项目删除功能或第二套 Markdown 写入器。

---

## 2. 架构与方案取舍

### 后端模块化拆分
将原单文件 `app.py` 保留为 FastAPI 路由与生命周期入口，把 V1.1 核心逻辑拆分为四个职责单一的模块（`hub/`）：
- `hub/store.py`：SQLite 状态库与自动迁移（`agents` 增加 `project_mode`、`allowed_projects`、`legacy_all_projects`；新增 `audit_logs` 与 `settings` 表），负责令牌读写、审计写入/查询/统计/导出/清理，以及恢复时的撤销态合并。
- `hub/authz.py`：纯函数/无状态依赖的项目级权限校验引擎，统一校验工具白名单、项目解析（名称、`workspace/name`、`external_id`）、默认项目规则、`bm_search` 批量/全局参数、`bm_move` 目标项目、跨项目路径前缀（`<other_project>/...`、`memory://<other_project>/...`）与路径穿越。
- `hub/graph.py`：基于 `entity` 与 `relation` 表的只读图谱查询（支持默认视图与单节点一跳展开、节点上限、双向链接/孤立/断链分类）；当 `bm_reader` 尚未被授予 `relation` 表的 `SELECT` 权限时优雅降级并给出明确提示。
- `hub/backup.py`：只读解析独立备份任务写入的 `BACKUP_STATUS_FILE`（默认 `/state/backup-status.json`），校验字段并返回状态摘要。

### 关键方案取舍
1. **旧令牌迁移（已确认方案 A）**：数据库迁移时为已有 V1.0 令牌写入 `project_mode='all'`、`legacy_all_projects=1`，不中断现有 Codex / Antigravity 连接；在管理界面醒目标注「旧版全部项目 · 建议迁移」，新建令牌默认要求选择具体项目（也允许显式勾选「全部项目」）。
2. **`bm_project_list` 隔离**：受限令牌调用 `bm_project_list` 时，不把未授权项目暴露给客户端；网关根据实时活跃项目列表过滤出该令牌可见的项目，按客户端请求的 `output_format` 返回 JSON 或文本列表。
3. **图谱数据源**：优先通过 PostgreSQL 只读角色查询 `entity` + `relation`（单次查询即可得到断链 `to_id IS NULL`、孤立节点与双向边，延迟低且易控节点上限），同步更新 `README.md` 说明 `bm_reader` 需补充 `relation` 的 `SELECT` 权限。
4. **备份边界**：独立的 `scripts/backup_hub.py` 负责备份（SQLite 在线备份 API + 笔记/校验清单）、校验与恢复（含防令牌复活合并逻辑），将状态摘要原子写入只读清单供网页展示。

---

## 3. 各模块详细规格

### 3.1 项目级授权（`hub/authz.py` + `hub/store.py`）
- **数据模型**：`agents` 表新增列：
  - `project_mode TEXT NOT NULL DEFAULT 'all'`（`'all'` 或 `'scoped'`）
  - `allowed_projects TEXT NOT NULL DEFAULT '[]'`（JSON 数组，保存稳定的 `project.external_id`）
  - `legacy_all_projects INTEGER NOT NULL DEFAULT 0`（V1.0 存量令牌迁移时置 `1`）
- **项目解析**：通过当前活跃项目目录（`id`, `name`, `external_id`, `is_default`）将参数中的 `name`、`local/<name>`、`workspace/<name>` 或 `external_id` 解析为标准项目对象。未知项目一律返回 `403`。
- **缺省项目规则**：
  - `bm_man`：不涉及项目数据，放行。
  - `bm_project_list`：放行，仅返回已授权项目。
  - `bm_search`：
    - 若 `all_projects=True`：对 `all` 令牌放行；对 `scoped` 令牌，若授权项目非空则改写为 `all_projects=False, projects=[授权项目名列表]`，否则返回 `403`。
    - 若传入 `projects`（列表）：逐项解析且必须全部在授权范围内，否则 `403`。
    - 若传入 `project`：必须解析为授权项目，否则 `403`。
    - 若三者均未传：若 `scoped` 仅授权 1 个项目则补齐该项目；若允许默认项目（`all` 或授权列表含默认项目）则补齐默认项目；否则 `403`。
  - 其余项目工具（`bm_read`, `bm_list`, `bm_find`, `bm_recent`, `bm_context`, `bm_write`, `bm_edit`, `bm_delete`, `bm_move`）：
    - `project` 缺失时：仅当令牌恰好授权 1 个项目，或令牌授权包含默认项目（或为 `all`）时自动补齐；否则 `403`。
    - `bm_move` 若传入 `destination_project`，必须同样解析并属于授权项目，否则 `403`。
- **跨项目路径与穿越防护**：
  - 检查 `identifier`、`path`、`directory`、`destination`：
    - 拒绝包含 `..` 路径段、`\`、`\0`。
    - 拒绝 `memory://<other>/...`（其中 `<other>` 解析到非当前目标项目，或非授权项目）。
    - 拒绝 `<other_project>/...` 前缀（其中首段匹配另一个已知项目名或 `external_id` 且不等于当前 `project`）。
- **未知工具**：不在 `READ | WRITE` 中的工具一律返回 `403` 并记录审计。

### 3.2 审计与 Agent 统计（`hub/store.py` + API）
- **数据模型**：`audit_logs` 表：
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `ts INTEGER NOT NULL`（Unix 秒）
  - `agent_id INTEGER`（关联 `agents.id`，令牌无效时可为 `NULL`）
  - `tool TEXT NOT NULL`（工具名或控制方法名）
  - `project TEXT`（规范化后的项目名或 `external_id`，多项目用逗号分隔，无项目为 `NULL`）
  - `outcome TEXT NOT NULL`（`'ok'` | `'denied'` | `'upstream_error'`）
  - `reason TEXT`（简短静态错误码，如 `'unauthorized_project'` / `'tool_forbidden'` / `'upstream_502'`，绝不包含请求正文、认证头、凭据或笔记内容）
  - `duration_ms INTEGER NOT NULL`
- **保留期与清理**：
  - `settings` 表保存 `audit_retention_days`（默认 `90`，范围 `1–365`）。
  - 提供 `GET /api/audit`（按 `agent_id`、`tool`、`project`、`outcome`、`limit` 分页筛选）、`GET /api/audit/stats`（按令牌统计 `ok`/`denied`/`upstream_error`/平均耗时）、`GET /api/audit/export`（`format=json|csv`，脱敏字段白名单）、`POST /api/audit/prune`（按保留天数清理并可更新默认保留期）。

### 3.3 知识图谱（`hub/graph.py` + `src/GraphView.vue`）
- **接口**：`GET /api/graph?project=<name>&center=<entity_id?>&limit=60`
  - `limit` 范围 `10–200`，默认 `60`。
  - 未指定 `center` 时：按当前项目取最近更新且度数较高的前 `limit` 个实存笔记节点，以及这些节点之间的边、由这些节点指向的断链节点（`to_id IS NULL`，标记 `kind: "broken"`，计入总节点数上限）。
  - 指定 `center` 时：返回以该节点为中心的一跳邻居（入边与出边，含断链）及对应边，前端可与当前图谱增量合并（不超过最大节点上限）。
  - 返回 `nodes`（`id`, `entity_id`, `label`, `file_path`, `kind`: `'note'|'isolated'|'broken'`, `degree`, `bidirectional_count`）、`edges`（`id`, `source`, `target`, `relation_type`, `bidirectional`）、`stats`（总笔记数、已加载节点数、孤立数、断链数、双向链接数、是否截断 `truncated`）。
- **前端**：`src/GraphView.vue` 使用 `cytoscape` 渲染，支持：
  - 区分实存节点、孤立节点、断链节点及双向边样式；
  - 点击实存节点显示详情并支持「打开原笔记」（跳到记忆库打开对应 `file_path`）或「展开一跳关系」；
  - 节点上限与截断提示、筛选开关（全部 / 仅双向 / 仅孤立 / 仅断链）。

### 3.4 备份与恢复（`hub/backup.py` + `scripts/backup_hub.py`）
- **状态清单**（`BACKUP_STATUS_FILE`，默认 `/state/backup-status.json`）：
  ```json
  {
    "version": 1,
    "last_success_at": 1798810000,
    "verified": true,
    "verified_at": 1798810005,
    "coverage": ["notes", "postgres", "hub_state"],
    "checksums": {"hub_state": "sha256:...", "notes_manifest": "sha256:..."},
    "notes_count": 22,
    "revoked_tokens_count": 3,
    "note": "ok"
  }
  ```
- **API**：`GET /api/backup`（只读返回清单状态或 `{"configured": false}`），在前端「概览」页展示最近成功时间、校验结果与覆盖范围。
- **防撤销回滚**：`scripts/backup_hub.py restore` 恢复 `hub.db` 时，若目标位置已存在当前 `hub.db`（或显式提供 `--preserve-revocations-from`），自动把现有数据库中的已撤销令牌（按 `digest` 匹配 `revoked IS NOT NULL`）合并回恢复后的数据库，确保旧快照绝不会重新激活已撤销令牌。

---

## 4. 验收与测试策略
1. **单元测试（`pytest`）**：覆盖 `hub/authz.py`（双项目隔离、跨项目路径、批量/全局搜索、跨项目移动、缺省项目、未知工具、旧令牌兼容）、`hub/store.py`（迁移、审计写入/统计/脱敏导出/清理、撤销合并防复活）、`hub/graph.py`（双向/孤立/断链、节点上限、一跳展开）、`hub/backup.py` 与 `scripts/backup_hub.py`（备份、校验、恢复防复活）。
2. **API 测试（FastAPI `TestClient`）**：覆盖全部新增与修改接口的鉴权、错误码与脱敏保证。
3. **前端构建**：`npm ci && npm run build`，确认产物体积与无构建错误。
4. **集成测试更新**：扩展 `tests/integration.py` 覆盖 V1.1 双项目授权隔离、审计记录与统计、图谱接口与备份状态接口。
