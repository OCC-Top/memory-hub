<div align="center">

# Memory Hub

**面向 Basic Memory 的自托管 Web 控制台与项目级 MCP 权限网关**

简体中文 | [English](README.en.md) | [Français](README.fr.md)

[![Release](https://img.shields.io/badge/release-v1.2.0-087968.svg)](https://github.com/OCC-Top/memory-hub/releases)
[![License](https://img.shields.io/badge/license-MITNC--1.1-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.13+-3776AB.svg)](https://www.python.org/)
[![Node](https://img.shields.io/badge/node-22+-339933.svg)](https://nodejs.org/)
[![Basic Memory](https://img.shields.io/badge/Basic%20Memory-1.1.0-087968.svg)](https://github.com/basicmachines-co/basic-memory)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17%20%2B%20pgvector-336791.svg)](https://github.com/pgvector/pgvector)

</div>

---

## 简介

Memory Hub 为使用 **PostgreSQL + pgvector** 的 **Basic Memory 1.1.0** 提供轻量化中文 Web 控制台和独立的 Agent MCP 接入网关。它专注于三个核心目标：**看见库里的内容、安全地修改笔记、精细控制并随时撤销每个 Agent 的访问权限**。

整个系统只维护一份笔记文件与一套向量索引，不引入额外大语言模型，不替换原有 MCP 地址，适合部署在可信私有网络中。

## 核心特性

- **工作空间概览**：实时展示各项目笔记数、向量分块、维度、PostgreSQL / pgvector 版本、数据库体积及只读备份状态。
- **记忆库与安全编辑**：按项目浏览 Markdown 笔记、实时安全预览（`markdown-it` + `DOMPurify`，禁用内联 HTML/脚本），支持全文、混合和语义向量检索；更新与删除强制携带上游版本校验值防止并发覆盖。
- **项目级 MCP 权限隔离（V1.1）**：为每个 Agent 签发独立的 Bearer 令牌（1–365 天，完整密钥仅显示一次），按稳定的项目标识（`project.external_id`）校验工具参数、跨项目路径、`bm_search` 批量/全局查询与 `bm_move` 目标项目，并在 `bm_project_list` 中过滤未授权项目。V1.0 存量令牌升级后自动保留兼容模式并在界面标注迁移提示。
- **审计日志与 Agent 统计（V1.1）**：按令牌内部编号记录调用时间、工具名、项目、结果（成功 / 拒绝 / 上游失败）及耗时，严禁记录请求正文、认证头、凭据或笔记内容；支持按条件筛选、JSON/CSV 脱敏导出以及可配置保留期的日志清理。
- **交互式知识图谱（V1.1）**：基于 Cytoscape.js 按项目按需加载与一跳展开关联节点，清晰区分双向链接、孤立笔记与断链，点击实存节点可直接打开原笔记并严格限制单次加载节点数。
- **防撤销复活的备份与恢复（V1.1）**：提供独立于容器的受限 CLI 工具（`scripts/backup_hub.py`），支持 SQLite 在线备份、SHA-256 校验与只读状态清单输出；恢复状态库时自动合并已有撤销记录，防止旧快照重新激活已撤销的令牌。

## 架构与安全边界

```text
Browser (HTTPS + Session Cookie) ──┐
                                   ▼
AI Agents (HTTPS + Bearer Token) ─► Memory Hub (FastAPI + Vue 3 + SQLite)
                                      ├── MCP 写入/检索 ──► Basic Memory 1.1.0 (Streamable HTTP)
                                      └── 只读统计/图谱 ──► PostgreSQL 17 + pgvector (bm_reader)
```

| 组件 | 职责 | 安全与数据边界 |
| --- | --- | --- |
| **前端**（Vue 3、Lucide、Cytoscape.js、markdown-it、DOMPurify） | 概览、记忆库、知识图谱、项目管理、访问令牌与审计 | 管理员使用 `Secure; HttpOnly; SameSite=Strict` 会话 Cookie（8 小时到期，重启失效） |
| **后端网关**（FastAPI、FastMCP、HTTPX） | 登录鉴权、项目级 MCP 代理、审计记录、只读备份清单 | 仅转发白名单工具与控制方法，绝不向上游透传客户端凭据 |
| **只读数据库池**（asyncpg） | 列表、统计与图谱关系查询 | 默认启用 `default_transaction_read_only=on` 与服务端叶证书固定验证 |
| **本地状态库**（SQLite） | 令牌摘要、授权范围、审计日志与管理员会话 | 持久化于独立目录；容器以 UID `1000`、只读根文件系统运行，无宿主机管理权限 |

## 多语言向量模型选择（按硬件配置）

多语言向量模型在**安装阶段**通过 `./install.sh` 结合主机内存自动推荐并选择，避免网页容器越权修改上游数据库。若需在安装后更换模型，可在宿主机运行 `scripts/switch_model.py` 并重建上游 Basic Memory 向量索引。

| 模型 | 维度 | 建议内存 | 磁盘占用 | 推荐 `semantic_min_similarity` | 适用场景 |
| --- | --- | --- | --- | --- | --- |
| `MiniLM-L12-v2`（`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`） | 384 | 0.5–1 GB | ~470 MB | `0.38` | 低内存设备 / 入门 NAS，轻量快速 |
| `paraphrase-multilingual-mpnet-base-v2` | 768 | 1.2–2 GB | ~1.1 GB | `0.42` | 4 GB+ 内存设备，语义均衡 |
| `intfloat/multilingual-e5-large` | 1024 | 2.5–4 GB | ~2.2 GB | `0.72` | 8 GB+ 内存设备，中/英/法短词与长句对齐最强 |

> 记忆库内仍可随时微调当前模型的 `semantic_min_similarity` 阈值；当无匹配结果时，可点击「展示低于阈值的笔记」临时放宽召回。

## 快速开始（发行版安装脚本）

从 [Releases](https://github.com/OCC-Top/memory-hub/releases/latest) 下载预构建安装包与校验文件：

```bash
curl -fsSLO https://github.com/OCC-Top/memory-hub/releases/download/v1.2.0/memory-hub-v1.2.0.tar.gz
curl -fsSLO https://github.com/OCC-Top/memory-hub/releases/download/v1.2.0/SHA256SUMS.txt
sha256sum -c SHA256SUMS.txt --ignore-missing

tar -xzf memory-hub-v1.2.0.tar.gz
cd memory-hub-v1.2.0
chmod +x install.sh
./install.sh
```

`install.sh` 会自动检测主机内存并引导选择多语言模型、默认阈值、`PUBLIC_HOSTS`、`ALLOW_NETS`、`BM_NETWORK`，生成 `compose.yaml` 与 `.env`，并通过 `scrypt` 加盐哈希设置初始管理密码（不在磁盘保存明文密码）。

### 1. 前置条件

- 已运行可访问的 **Basic Memory 1.1.0**（Streamable HTTP）以及 **PostgreSQL 17 + pgvector**。
- 在 PostgreSQL 中准备只读角色 `bm_reader`（数据库示例名 `basic_memory`）：

```sql
GRANT USAGE ON SCHEMA public TO bm_reader;
GRANT SELECT ON TABLE public.project, public.entity, public.relation, public.search_vector_embeddings TO bm_reader;
```

> 若暂未授予 `relation` 表权限，除「知识图谱」外的全部功能仍可正常运行。

### 2. 准备配置文件与密钥

```bash
cp compose.example.yaml compose.yaml
mkdir -p data secrets
```

确保 `data/` 和 `secrets/` 仅允许容器 UID `1000` 与管理员访问，并将以下文件放入 `secrets/`（**切勿提交到 Git**）：

| 文件 | 说明 |
| --- | --- |
| `admin` | *(仅首次初始化可选)* 至少 20 位的高熵随机初始密码；首次启动后自动以 `scrypt` 加盐哈希存入 `hub.db`，随后可删除该明文文件；也可直接运行 `scripts/reset_password.py` 初始化 |
| `reader` | PostgreSQL 只读角色 `bm_reader` 的密码 |
| `pg.crt` | PostgreSQL 服务端叶证书 PEM，用于固定 TLS 验证（轮换时同步更新） |
| `server.crt`、`server.key` | Memory Hub 的 HTTPS 证书链及私钥 |

### 3. 设置环境变量并启动

在本地 `compose.yaml` 或 `.env` 中配置：

- `BM_NETWORK`：现有 Basic Memory 所在的外部 Docker 网络名
- `PUBLIC_HOSTS`：允许访问的 HTTPS `主机:端口`（小写，逗号分隔）
- `ALLOW_NETS`：容器实际看到的来源网段 CIDR（逗号分隔）
- `MCP_URL` / `PGHOST`：内部网络中的上游 Basic Memory 与 PostgreSQL 地址
- `BACKUP_STATUS_FILE`（可选）：只读备份状态清单路径，默认 `/state/backup-status.json`

启动服务：

```bash
docker compose up -d --build
```

打开对应的 HTTPS 地址登录控制台，先验证概览、精确路径读取与知识图谱，再为各 Agent 签发令牌。

## Agent MCP 接入与项目级权限

每个 Agent 应使用在「访问令牌」页面单独签发的 Bearer 令牌接入：

- **接入地址**：`https://<host>:8444/mcp`
- **传输协议**：Streamable HTTP（不支持独立常驻 GET 事件流）
- **认证方式**：`Authorization: Bearer <token>`（建议通过密钥管理器或受控环境变量注入）

权限与隔离规则：

- **默认最小权限**：新建令牌默认选择「限定指定项目」和「只读」，有效期 1–365 天；确需修改时再授予「读写及删除」。
- **严格隔离**：服务端校验 `project`、`projects`、`all_projects`、`destination_project` 以及 `<project>/path`、`memory://`、`..` 路径穿越；无法通过代理创建或删除项目。
- **V1.0 平滑迁移**：从 V1.0 升级后，存量令牌默认保持「旧版全部项目」并在界面显著标注差异，便于逐个替换为限定项目的新令牌后再撤销旧令牌。

## 备份与恢复

网页容器本身不持有宿主机管理权限。请通过宿主机定时任务或独立维护脚本运行仓库内置的受限工具 `scripts/backup_hub.py`：

```bash
# 1. 创建一致性备份并更新控制台只读状态清单
python3 scripts/backup_hub.py backup \
  --state-db ./data/hub.db \
  --notes-dir /path/to/notes \
  --out-dir /path/to/backup-bundle \
  --status-file ./data/backup-status.json

# 2. 校验备份包内所有 SHA-256 校验值与 SQLite 完整性
python3 scripts/backup_hub.py verify --bundle /path/to/backup-bundle

# 3. 恢复状态库与笔记（自动保留已有撤销记录，防止旧快照复活已撤销令牌）
python3 scripts/backup_hub.py restore \
  --bundle /path/to/backup-bundle \
  --state-db ./data/hub.db \
  --notes-dir /path/to/notes \
  --preserve-revocations-from /path/to/current-hub.db
```

## 开发与测试

要求 **Node 22+** 和 **Python 3.13+**。

```bash
# 安装依赖并构建前端（产物输出到 dist/）
npm ci && npm run build
pip install -r requirements.txt pytest

# 运行单元测试与 API 测试（项目隔离、审计脱敏、图谱与防复活恢复）
PYTHONPATH=. pytest -v
```

### 集成测试（仅限隔离环境）

`tests/integration.py` 会执行真实写入与删除，**严禁指向生产环境**。在完全隔离的临时测试栈中设置环境变量后运行：

```bash
DISPOSABLE_TEST=YES \
TEST_URL=https://127.0.0.1:8444 \
TEST_CA=/path/to/test-ca.crt \
TEST_PASSWORD_FILE=/path/to/test-admin-password \
python3 tests/integration.py
```

## 开发路线图

详细分阶段设计、取舍与验收标准见 [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)：

- **V1.0**（已实现）：基础 Web 控制台、Markdown 安全编辑预览、全文/混合/向量检索、独立 Agent 令牌与撤销。
- **V1.1**（已实现）：项目级权限隔离、脱敏审计与统计、Cytoscape.js 知识图谱、只读备份状态与防撤销复活恢复。
- **V2.0**（规划中）：版本历史与并发安全回滚、基于向量的重复检测与合并建议、孤立与过期内容复核清单。

## 许可证

本项目采用 **MIT + No Capture License (MITNC-1.1)**（SPDX 标识：`LicenseRef-MITNC-1.1`），属于 Source-Available 许可证（非 OSI 开源许可证）。对所有非排除方（non-Excluded Parties）免费授予使用、复制、修改、分发与商业使用的权利，同时保留文本与数据挖掘（TDM）权利并排除符合特定行为条件的实体。完整条款见 [LICENSE](LICENSE)。
