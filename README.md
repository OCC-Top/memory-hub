# Memory Hub

自托管的中文 Web 控制台，适用于使用 PostgreSQL 和 pgvector 的 Basic Memory 1.1.0。一个管理账号，桌面与移动端布局。独立部署，不替换已有 MCP 地址。

- 查看项目、笔记数、向量数、维度、PostgreSQL、pgvector 版本以及只读备份状态。
- 按项目浏览 Markdown，实时预览，创建、修改和删除笔记。更新及删除使用 Basic Memory 的版本校验值。
- 支持全文、混合和向量检索。模型与索引由上游 Basic Memory 管理。
- 新建与切换项目。项目文件存储在 Basic Memory 容器中的持久化目录。
- 为 Agent 签发项目级只读或读写令牌，可设置 1–365 天有效期、查看调用统计与脱敏审计日志、按保留期清理及随时撤销。只在签发时显示完整令牌。
- 知识图谱视图（Cytoscape.js）：按项目按需加载与一跳展开，区分双向链接、孤立笔记与断链，点击节点打开原笔记。

[开发路线与分阶段验收](docs/DEVELOPMENT.md) · V1.0 与 V1.1 已实现，V2.0 为规划。

## 数据流与权限

Vue 3、Lucide、Cytoscape.js、markdown-it、DOMPurify 构成前端。FastAPI 后端通过 FastMCP 连接 Basic Memory，所有笔记变更由上游写入。asyncpg 使用只读角色查询统计、笔记列表与图谱关系。令牌摘要、项目授权范围、审计日志和管理员会话保存在独立 SQLite 文件中。无需调用外部语言模型。

管理页面使用 HTTPS 和 Secure、HttpOnly、SameSite=Strict 会话 Cookie，8 小时后到期，重启清除登录会话。令牌不会因重启失效。仅部署在可信私网中，客户端需信任服务证书的签发 CA。不要给容器挂载 Docker socket 或宿主机管理凭据。

新 Agent 优先在「访问令牌」中单独签发短期、限定具体项目的只读令牌，确需修改时再授予读写权限。每个 Agent 使用自己的令牌连接 `https://<host>:8444/mcp`，传输为 Streamable HTTP，认证为 Bearer。此入口仅代理基本工具协议，支持初始化、工具列表和调用，按请求返回 JSON 或缓冲的 SSE，不提供独立常驻 GET 事件流。服务端按稳定项目标识（`project.external_id`）校验工具参数、跨项目路径、`bm_search` 批量/全局查询以及 `bm_move` 目标项目，并在 `bm_project_list` 中过滤未授权项目。V1.0 存量令牌在迁移后默认保持「旧版全部项目」并在界面标出差异，便于逐步替换而不中断现有连接。两者都不能通过该入口创建项目。撤销只影响本服务签发的令牌，已有外部入口由原网关管理。上游原始 MCP 接口只应挂在受信任的内部网络。

## 备份与恢复

仓库提供独立运行的受限脚本 `scripts/backup_hub.py`（在宿主机或独立维护任务中运行，网页容器不持有宿主机权限）：

- `python3 scripts/backup_hub.py backup --state-db ./data/hub.db --notes-dir <notes> --out-dir <bundle> --status-file ./data/backup-status.json`：使用 SQLite 在线备份 API 备份管理状态，计算笔记与产物 SHA-256 校验值，并原子更新只读状态清单供概览页展示。
- `python3 scripts/backup_hub.py verify --bundle <bundle>`：校验清单中所有文件与 SQLite 完整性。
- `python3 scripts/backup_hub.py restore --bundle <bundle> --state-db ./data/hub.db [--notes-dir <notes>] [--preserve-revocations-from <current_hub.db>]`：恢复状态库与笔记，并自动合并已有或指定的撤销记录，防止恢复旧快照后重新启用已撤销的令牌。

## Docker 部署

1. 准备可访问的 Basic Memory 1.1.0 Streamable HTTP 服务、PostgreSQL 17 和 pgvector。示例使用数据库 `basic_memory`、角色 `bm_reader`，需要 public schema 的 `USAGE` 和 `project`、`entity`、`relation`、`search_vector_embeddings` 的 `SELECT`（若暂未授权 `relation`，除知识图谱外其余功能仍可正常运行）。上游 MCP 应允许创建项目，并将 `PROJECT_ROOT` 所在目录持久化。
2. 复制 `compose.example.yaml` 为本地 `compose.yaml`，设置 `BM_NETWORK`、`PUBLIC_HOSTS`（小写主机名及端口，逗号分隔）和 `ALLOW_NETS`（容器实际看到的来源 CIDR，逗号分隔）。确认 `MCP_URL` 和 `PGHOST` 对应网络内的服务。可选设置 `BACKUP_STATUS_FILE`（默认 `/state/backup-status.json`）。默认只发布到宿主机回环地址，按需绑定私网地址。转发器或 Docker NAT 可能改变源 IP，需在转发前另设访问限制。使用单进程运行。
3. 创建 `data/` 和 `secrets/`，仅允许容器 UID 1000 及管理员访问。`data/` 需可写。将以下文件放入 `secrets/`，不要提交到仓库。

| 文件 | 用途 |
| --- | --- |
| admin | 高熵随机管理密码，建议使用 `openssl rand -hex 32` 生成，最少 20 个字符 |
| reader | 只读数据库角色密码 |
| pg.crt | PostgreSQL 的实际服务端叶证书 PEM，用于固定验证，轮换时同步更新 |
| server.crt、server.key | HTTPS 证书链与对应私钥 |

4. 执行 `docker compose up -d --build`。打开 HTTPS 地址登录。验证服务状态、精确路径读取与项目隔离，再为 Agent 创建令牌。更换管理密码时更新 `admin` 文件并重启服务。备份时单独保护 `data/`、`secrets/` 和上游项目数据。

## 开发与测试

使用 Node 22、Python 3.13。执行 `npm ci && npm run build` 和 `pip install -r requirements.txt`。后端从当前工作目录加载 `dist/`。Dockerfile 包含前端构建和 Python 依赖安装步骤。生产环境默认强制验证数据库 TLS。

- 单元测试与 API 测试：`pytest -v`（覆盖项目隔离、跨项目路径防护、审计脱敏与清理、图谱构建与防撤销复活恢复）。
- `tests/integration.py` 是真实写入测试，**只用于隔离的临时数据库和 Basic Memory 实例**。准备 `TEST_URL`、`TEST_CA`（PEM 文件路径）、`TEST_PASSWORD_FILE`（测试管理密码路径），设置 `DISPOSABLE_TEST=YES` 后运行 `python tests/integration.py`。测试会创建独立双项目和临时令牌，验证项目隔离、审计与图谱接口，应在完成后移除整个测试环境。仅在完全隔离的临时网络中可设置 `LAB_PLAINTEXT_DB=1`。跨语言用例使用多语言 MiniLM。
