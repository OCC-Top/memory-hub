# Memory Hub OAuth 2.1 认证设计方案

**状态**：已获批准（2027-01-02）。实现内置 MCP OAuth 2.1 授权服务器，与现有手工 Bearer 令牌并行共存，不引入任何额外 Python 依赖或外部 IdP。

## 目标与边界

- **目标**：让支持 MCP OAuth 2.1 的客户端（如 Claude、ChatGPT Connectors、Codex、Cursor 等）填入 `https://<host>/mcp` 后，可通过标准自动发现、动态客户端注册（DCR）与 PKCE `S256` 授权码流程，由管理员在浏览器确认权限与项目范围后连接。
- **非目标**：不实现外部 IdP（Google / GitHub / Authentik）的网页后台 SSO 登录；不影响现有手工 Bearer 令牌与本机 Codex / Antigravity 接入。
- **向后兼容**：现有 `agents`、`sessions`、`audit_logs` 表的手工令牌继续有效；OAuth 令牌直接写入 `agents` 表（`auth_type='oauth'`），复用同一套只读/读写、项目级隔离、审计日志与撤销逻辑。

## 标准端点

| 路径 | 方法 | 规范 / 用途 |
|---|---|---|
| `/.well-known/oauth-protected-resource` | `GET` | RFC 9728 受保护资源元数据（同时提供 `/mcp` 子路径别名） |
| `/.well-known/oauth-authorization-server` | `GET` | RFC 8414 授权服务器元数据 |
| `/oauth/register` | `POST` | RFC 7591 动态客户端注册（可用 `OAUTH_DCR_ENABLED=0` 关闭） |
| `/oauth/authorize` | `GET`, `POST` | 授权确认页（复用管理员密码或当前后台会话，选择权限与项目范围） |
| `/oauth/token` | `POST` | `authorization_code` 与 `refresh_token` 交换（支持表单与 JSON） |
| `/oauth/revoke` | `POST` | RFC 7009 撤销访问令牌或刷新令牌 |

## 安全不变量

1. **强制 PKCE `S256`**：拒绝 `plain` 或缺失 `code_challenge`；校验 `code_verifier` 长度（43–128）及字符集，常量时间比对。
2. **回调 URI 严格校验**：仅允许 `https://` 或回环 `http://127.0.0.1` / `localhost` / `[::1]`；拒绝 fragment、内嵌凭据、通配符及其他协议；授权时精确匹配已注册回调。
3. **资源绑定（RFC 8707）**：`resource` 默认并限定为当前 `https://<host>/mcp`（或 `https://<host>`），拒绝其他目标。
4. **刷新令牌轮换与重放检测**：每次刷新作废旧 `refresh_token` 并签发新令牌对（保持同一 `family_id` 与剩余有效期）；若已使用或已撤销的 `refresh_token` 再次出现，立即吊销整个令牌族并撤销关联 `agent_id`。
5. **统一撤销**：在后台「访问令牌」撤销或彻底删除 OAuth 记录，或调用 `/oauth/revoke`，会同时失效对应的访问令牌与全部刷新令牌。
6. **DCR 防滥用**：按 IP 限流（20 次/小时）并限制最大注册客户端数量（`OAUTH_MAX_CLIENTS`，默认 100）。
7. **授权页防护**：使用 `HttpOnly; Secure; SameSite=Lax` `__Host-oauth-csrf` Cookie 校验 CSRF；密码错误复用登录限流；页面无内联脚本，满足严格 CSP。

## 公网反向代理放行清单

用户需在公网 Nginx 代理中为 `memoryhub.fyh.ink` 新增放行：
- `GET /.well-known/oauth-protected-resource`（及 `/.well-known/oauth-protected-resource/mcp`）
- `GET /.well-known/oauth-authorization-server`
- `GET, POST /oauth/authorize`
- `POST /oauth/register`
- `POST /oauth/token`
- `POST /oauth/revoke`

（`/oauth/token` 与 `/oauth/revoke` 需允许 `application/x-www-form-urlencoded` 请求体，且不缓存。）
