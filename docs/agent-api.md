# 邮件网关 Agent API 手册

> 适用版本：1.3.0（`/api/agent/*` 临时 Key 自 1.1.0 起，会话与专属 `mgw_` 密钥自 1.2.0 起，SMTP 收信自 1.3.0 起）。
> 面向对象：需要代替管理员维护邮件网关、或经网关发信的 Agent / 插件 / 自动化脚本。
> 配套入口文档：[../README.md](../README.md)、[../AGENTS.md](../AGENTS.md)

邮件网关 Agent API 让 Agent 用**临时高权限 Key（`mgk_…`）**完成以下操作：

- 发信（走 163 / QQ 等账号池的自动均衡，或指定账号、或按 `from` 精确指定）；
- 查看、新增、修改、删除**发件账号**（163 / QQ 授权码池），测试账号发信（授权码永不回传）；
- 查看、新建、修改、启停、轮换、删除**会话（接入方）**，拿到每个会话专属的 `mgw_` 发信密钥（同一会话下的多个脚本 / 定时任务共用一把）；
- 查看发送记录（可按账号、成功/失败、会话筛选）、统计与今日用量；
- 查看、修改网关设置（发信 API 端口、SMTP 收信端口、失败冷却、单次最多尝试账号数、对外地址）。

---

## 1. 服务地址

| 用途 | 地址 | 说明 |
| --- | --- | --- |
| 独立发信 API（**Agent 推荐**） | `http://100.100.10.77:18765` | 需要 `mgw_` / `mgk_` Key；明文 HTTP，只建议在局域网 / Tailscale 内使用，不要映射公网 |
| 飞牛统一网关 | `http://100.100.10.77/app/mail-gateway` | 管理界面与 `/api/*` 都走这里（飞牛登录态校验）；`/api/agent/*` 在这里也可用。管理接口（`/api/accounts`、`/api/sessions`、`/api/agent-keys` 等）**只在飞牛网关侧可用**，独立端口只提供 `/api/v1/*` 与 `/api/agent/*` |
| SMTP 收信（邮箱式接入，1.3.0） | `100.100.10.77:2525` | 明文 SMTP，`AUTH PLAIN / LOGIN`，用户名 = 会话标识、密码 = 会话专属 `mgw_` 密钥；给原生 BetterGI 等只支持 SMTP 的客户端用；不要映射公网 |
| 健康检查 | `GET http://100.100.10.77:18765/api/health` | 无需 Key，返回 `{ok, app, version}` |

> 本服务没有管理员密码登录 API。需要 `mgk_` 临时 Key 时，请管理员在管理界面「接入」页生成（或已有 `mgk_` 且具备 `settings:write` 的话先确认自己权限）；`mgk_` **不能**创建 / 吊销 / 列出其他 `mgk_` 临时 Key（防提权）。

---

## 2. 生成临时高权限 Key（管理员操作）

1. 管理员打开邮件网关（飞牛桌面图标或独立页面）→ 左侧「**接入**」页 → 拉到底部「**临时高权限 Key**」。
2. 点「生成临时 Key」，填写：
   - **用途 / 领取人**：例如「Agent 维护邮件网关」「给某对话排查发信失败」；
   - **有效期（分钟）**：`1～1440`，默认 `60`；
   - **权限范围**（默认全选，按最小权限勾选）。
3. 点「生成」。完整明文只在成功弹层里显示一次，格式：

```
mgk_<8位十六进制ID>_<随机串>
```

- 服务端只保存 `sha256` 哈希与前缀，**不保存明文**，离开弹层后无法再次查看；
- 列表显示用途、前缀、权限范围、状态（生效中 / 已过期 / 已吊销）、剩余时间、请求数与成功 / 失败统计；
- 管理员可随时「吊销」，过期或吊销后该 Key 的请求立即返回 `401`（`agent_key_expired` / `agent_key_revoked`）；
- 过期或吊销超过 30 天的记录会在下次生成时自动清理。

**不要把 Key 放进 URL 查询参数**（可能被访问日志记录），只放请求头；不要写进仓库、聊天记录或日志。

### 权限范围（scope）

| scope | 能做什么 |
| --- | --- |
| `send` | 调用 `/api/agent/send` 或 `/api/v1/send` 发信（同样走自动均衡与失败切换） |
| `sessions:read` | 查看会话列表、各自专属的 `mgw_` 发信**密钥明文**与发送统计（按需授予） |
| `sessions:write` | 新建、修改、启停、轮换、删除会话及其专属密钥 |
| `accounts:read` | 查看发件账号列表、今日用量与状态（授权码不回传） |
| `accounts:write` | 新增、修改、删除、停用发件账号，测试账号发信 |
| `keys:read` | 查看旧版 `mgw_` 调用密钥列表与统计（不含明文；新接入请用会话密钥） |
| `keys:write` | 创建、启停、删除旧版 `mgw_` 调用密钥（明文只在创建时返回一次，会同步建同名会话） |
| `logs:read` | 查看发送历史（可按会话筛选）、失败原因、统计与今日用量 |
| `settings:read` | 查看 API 端口、SMTP 收信端口、失败冷却、重试次数、对外地址等设置 |
| `settings:write` | 修改上述设置（立即生效，端口会热重启） |

---

## 3. 鉴权与通用约定

| 项目 | 说明 |
| --- | --- |
| 鉴权方式一 | `Authorization: Bearer mgk_...` |
| 鉴权方式二 | `X-API-Key: mgk_...` |
| 内容类型 | `GET` 无 body；其余 `Content-Type: application/json`（UTF-8） |
| 发信请求字段 | 与 `/api/v1/send` 完全一致，见下文第 5 节与 README「发信 API」 |
| 响应格式 | 成功 `{ "ok": true, ... }`；失败 `{ "ok": false, "code": "...", "error": "...", "message": "..." }` |
| 次数统计 | 每次成功鉴权都会累计该临时 Key 的 `requests` 与最近使用时间；发信成功 / 失败另记 `ok / failed` |

常见 HTTP 状态：

| HTTP | `code` | 含义 |
| --- | --- | --- |
| 400 | `bad_request` | 参数错误（字段缺失 / 格式不对 / 端口冲突 / 账号不存在于自动模式等） |
| 401 | `unauthorized` | 缺少或无效 Key |
| 401 | `agent_key_expired` / `agent_key_revoked` | 临时 Key 已过期 / 已被吊销 |
| 403 | `forbidden` | 当前临时 Key 缺少该操作需要的 scope（`error` 里写明缺哪个） |
| 404 | `account_not_found` / `session_not_found` / `not_found` | 资源或路径不存在 |
| 409 | `session_exists` | 会话标识重名 |
| 429 | `quota_exhausted` | 所有启用账号今日额度都已用完（次日 00:00 Asia/Shanghai 重置） |
| 502 | `send_failed` | 尝试过的账号全部发送失败，响应带 `attempts`（每个账号的失败原因） |
| 503 | `no_account` / `all_cooldown` | 没有启用的发件账号 / 所有账号都在失败冷却中 |

---

## 4. 接口一览（`/api/agent/*`）

### 4.1 当前 Key 与发信

| 接口 | 需要 scope | 说明 |
| --- | --- | --- |
| `GET /api/agent/me` | 任意有效 Key | 当前 Key 信息（名称、权限、过期时间、请求 / 成功 / 失败统计）、服务器版本与时间、可用权限目录 |
| `POST /api/agent/send` | `send` | 发信；请求 / 响应与 `/api/v1/send` 相同，成功 / 失败计入该临时 Key 统计 |

```bash
BASE=http://100.100.10.77:18765
KEY=mgk_你的临时Key

# 看看这把 Key 是谁、有什么权限、什么时候过期
curl -s "$BASE/api/agent/me" -H "X-API-Key: $KEY"

# 自动均衡发信（不传 from）
curl -s -X POST "$BASE/api/agent/send" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"to":"you@qq.com","subject":"服务器告警","text":"磁盘使用率 92%","html":"<p>磁盘使用率 <b>92%</b></p>"}'

# 指定从某个发件账号发出（from = 账号 ID / 账号名 / 邮箱地址，大小写不敏感）
curl -s -X POST "$BASE/api/agent/send" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"from":"notice@163.com","to":["a@qq.com","b@qq.com"],"subject":"每日报告","text":"详见正文"}'
```

发信请求字段（与 `/api/v1/send` 相同）：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `to` | 是 | 收件人：字符串、逗号分隔或数组（别名 `recipient` / `recipients`），`to+cc+bcc` 总数 ≤ 50 |
| `subject` | 是 | 主题，最长 500 字符 |
| `text` / `html` | 二选一 | 纯文本正文 / HTML 正文，至少填一个（都填则为 multipart/alternative） |
| `from` | 否 | 指定发件账号（邮箱地址 / 账号 ID / 账号名称；别名 `account` / `from_account` / `from_email`）；不传则**自动均衡** |
| `from_name` | 否 | 发件人显示名（不传用账号里保存的显示名） |
| `cc` / `bcc` | 否 | 抄送 / 密送，格式同 `to` |
| `attachments` | 否 | 数组 `[{"filename":"a.pdf","content_base64":"JVBERi0…","content_type":"application/pdf"}]`，也接受 `data:...;base64,` 前缀（别名 `content`），总大小 ≤ 10 MB |

成功响应（HTTP 200）：`{ok, id, mode("auto"|"fixed"), account{id,name,email}, message_id, attempts[{account_id,account_name,account_email,ok,error,ms}], quota{daily_limit,today_ok,remaining}}`。`mode=auto` 且前面账号失败时 `attempts` 会有多条，最后一条 `ok:true` 即最终使用的账号。

### 4.2 发件账号（`accounts:*`）

| 接口 | 需要 scope | 说明 |
| --- | --- | --- |
| `GET /api/agent/accounts` | `accounts:read` | `{ok, day, accounts:[...]}`：账号列表（含状态 `ready/cooldown/quota_exhausted/disabled`、今日成功失败、今日剩余额度、最近错误；**永不回传授权码**，只有 `has_password`） |
| `POST /api/agent/accounts` | `accounts:write` | 新增账号 → `{ok, item}` |
| `POST|PUT /api/agent/accounts/<id>` | `accounts:write` | 修改账号（部分字段合并，未传字段保持不变；`password` 留空 / 不传表示不改授权码；改认证信息会清掉该账号的失败冷却）→ `{ok, item}` |
| `DELETE /api/agent/accounts/<id>` | `accounts:write` | 删除账号 → `{ok, deleted:...}`（统计一并清理；历史记录保留） |
| `POST /api/agent/accounts/<id>/test` | `accounts:write` | 用指定账号真实发一封测试邮件，body `{"to":"你的邮箱","subject":"可选","text":"可选"}` |

账号字段（新增时必填 `email`、`smtp_host`；其余可省）：

| 字段 | 说明 |
| --- | --- |
| `email` | 发件邮箱地址（也是 SMTP 登录账号 / `From` 地址） |
| `name` | 账号名称（不填取邮箱前缀），`from` 可按它指定 |
| `smtp_host` | SMTP 服务器：163 → `smtp.163.com`，QQ → `smtp.qq.com`，139 → `smtp.139.com` |
| `smtp_port` | 端口；`security=ssl` 默认 465，`starttls` 默认 587，`plain` 默认 25 |
| `security` | `ssl`（默认）/ `starttls` / `plain` |
| `username` | SMTP 用户名，默认同 `email` |
| `password` | SMTP 授权码 / 密码（163、QQ 都是授权码，**不是**邮箱登录密码） |
| `from_name` | 发件人显示名 |
| `daily_limit` | 每日额度（整数，0 = 未知 / 不限；填了才会按剩余额度加权，未知账号参与平均剩余；全未知则严格交替轮询） |
| `enabled` | 是否启用（默认 true） |
| `remark` | 备注 |

```bash
# 新增一个账号（授权码用占位符，勿把真实授权码写进仓库 / 日志）
curl -s -X POST "$BASE/api/agent/accounts" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"name":"163 主号","email":"notice@163.com","smtp_host":"smtp.163.com","smtp_port":465,"security":"ssl","password":"<163授权码>","daily_limit":50}'

# 测试该账号真实发一封
curl -s -X POST "$BASE/api/agent/accounts/a_1b2c3d4/test" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"to":"you@qq.com"}'
```

### 4.3 会话与专属 `mgw_` 密钥（`sessions:*`，推荐接入方式）

一个**会话** = 一个接入方（如 `bettergi`、`qinglong-签到`、`webhook-hub-某会话`），绑定一把专属 `mgw_` 发信密钥；同一会话下的多个脚本 / 定时任务共用一把，统计与发送记录归到该会话。会话标识 `name` 必须匹配 `^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$`。

| 接口 | 需要 scope | 说明 |
| --- | --- | --- |
| `GET /api/agent/sessions` | `sessions:read` | `{ok, sessions:[...]}`；每项含 `id`（`c_xxxxxxxx`）、`name`、`display_name`、`remark`、`enabled`、`key_prefix`、**`key`（专属 `mgw_` 明文，旧版迁移来的为空串）**、`key_available`、`stats{requests, ok, failed, today_ok, today_failed, last_used_at}` |
| `POST /api/agent/sessions` | `sessions:write` | 新建会话，body `{name, display_name?, remark?, enabled?}` → `{ok, item}`，`item.key` 即新生成的专属密钥 |
| `POST|PUT /api/agent/sessions/<id>` | `sessions:write` | 修改会话（`<id>` 可用会话 ID 或会话标识）；可传 `name` / `display_name` / `remark` / `enabled`；改 `name` 会同步旧密钥记录名，统计与历史不变 |
| `POST /api/agent/sessions/<id>/toggle` | `sessions:write` | body `{"enabled": true|false}`，启停会话（等同启停其专属密钥） |
| `POST /api/agent/sessions/<id>/rotate` | `sessions:write` | 轮换专属密钥，返回新 `item.key`；**旧密钥立即失效**（会话 ID、统计、历史延续） |
| `DELETE /api/agent/sessions/<id>` | `sessions:write` | 删除会话及其专属密钥与统计 |

```bash
# 给新接入方建一个会话并拿到它的专属 mgw_ 密钥
curl -s -X POST "$BASE/api/agent/sessions" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"name":"bettergi","display_name":"BetterGI","remark":"BetterGI 邮件通知"}'

# 轮换密钥（旧密钥立刻失效，接入方需同步换新）
curl -s -X POST "$BASE/api/agent/sessions/bettergi/rotate" -H "X-API-Key: $KEY"
```

拿到 `mgw_` 后，接入方两种用法：

1. **HTTP 发信**：`POST http://100.100.10.77:18765/api/v1/send`，请求头 `X-API-Key: mgw_...`（或 `Authorization: Bearer mgw_...`），body 同上文 `to / subject / text|html / from...`。
2. **SMTP 发信（1.3.0，原生 BetterGI 等）**：`SMTP 服务器 = 100.100.10.77`、`端口 = 2525`、`用户名 = 会话标识（如 bettergi）`、`密码 = 该会话的 mgw_ 密钥`、加密不勾。细节见第 6 节。

### 4.4 发送记录、统计与设置

| 接口 | 需要 scope | 说明 |
| --- | --- | --- |
| `GET /api/agent/logs?limit=&account=&status=&session=` | `logs:read` | 发送历史（默认 `limit=100`，最多按实现截断）；`account` = 账号 ID，`status` = `ok` / `failed`，`session` = 会话 ID 或会话标识；返回 `{ok, logs:[...]}`，每条含主题、时间、发件人 / 收件人（已脱敏）、结果、耗时、所属会话、`source`（`api` 独立端口 / `ui` 管理界面快速测试 / `smtp` SMTP 收信 / `agent` Agent API / `test` 账号测试）等 |
| `GET /api/agent/stats` | `logs:read` | 汇总（今日成功 / 失败、累计、已知剩余额度）、按账号统计、按调用密钥 / 会话统计与冷却状态 |
| `GET /api/agent/settings` | `settings:read` | `{ok, settings{api_enabled,api_bind,api_port,smtp_enabled,smtp_bind,smtp_port,cooldown_minutes,max_attempts,public_url}, api{...状态}, smtp{...状态}}` |
| `POST|PUT /api/agent/settings` | `settings:write` | 修改上述任意字段（未传保持不变）→ `{ok, settings, api, smtp}`；端口变更立即热重启对应监听；SMTP 与 API 都启用且端口相同（任一方 `0.0.0.0` 即算冲突）返回 400 |

设置项约束：`api_bind` / `smtp_bind` 只允许 `[A-Za-z0-9.:-]`；`api_port` / `smtp_port` 范围 `1024～65535`；`max_attempts` ≥ 1；`cooldown_minutes` ≥ 0（0 = 不冷却）；`public_url` 可留空（自动用访问域名 + 端口）。

### 4.5 旧版调用密钥（`keys:*`，仅兼容旧脚本）

| 接口 | 需要 scope | 说明 |
| --- | --- | --- |
| `GET /api/agent/keys` | `keys:read` | 旧版 `mgw_` 调用密钥列表与统计（不含明文） |
| `POST /api/agent/keys` | `keys:write` | 新建旧版密钥（同时自动建同名会话，明文只在创建响应里返回一次） |
| `POST /api/agent/keys/<id>/toggle` | `keys:write` | body `{"enabled": true|false}`，启停密钥（同步启停其会话） |
| `DELETE /api/agent/keys/<id>` | `keys:write` | 删除密钥（同步删除其会话） |

新接入请直接用「会话」的专属 `mgw_` 密钥，不要再新建旧版密钥。

---

## 5. 发信路径与均衡（Agent 需要知道的）

- **不传 `from` → 自动均衡**：候选 = 启用 + 不在冷却 + 未超今日额度；权重 = 今日剩余额度（`daily_limit=0` 的账号取已知额度账号平均剩余，全部未知则为 1 → 严格交替轮询），按平滑加权轮询选号；失败自动冷却该账号并换下一个，最多尝试 `max_attempts` 个账号。
- **传 `from` → 指定邮箱**：只用该账号，忽略额度与冷却，失败不切换（仍计入统计并进入冷却供之后自动模式参考）。
- 所有账号额度用完 → `429 quota_exhausted`；全部冷却 → `503 all_cooldown`；尝试过的账号全部失败 → `502 send_failed` 且带 `attempts`。
- 每日 0 点（`Asia/Shanghai`）自动清零今日计数；发送历史最多保留 5000 行（超 4 MB 自动裁剪）。
- Agent 自己调用 `/api/agent/send` 时：请求统计记到 `mgk_` 临时 Key 上（不占某个会话），发送记录 `source="agent"`。

---

## 6. SMTP 收信（1.3.0，邮箱式接入）

原生 [BetterGI](https://github.com/babalae/better-genshin-impact) 等只支持 SMTP 的客户端把网关当一个普通邮箱填：

| 项目 | 值 |
| --- | --- |
| 服务器 | NAS 局域网 / Tailscale IP（如 `100.100.10.77`） |
| 端口 | `2525`（默认；设置里可改 `smtp_port` 或关闭 `smtp_enabled`） |
| 加密 | 无（仅明文，**不通告 STARTTLS**、`STARTTLS` 命令回 502；BetterGI 用 465 / 587 会强制 SSL / STARTTLS 而失败，必须填 2525） |
| 用户名 | 会话标识（如 `bettergi`；也可填会话 ID、`bettergi@任意后缀` 或留空；填反了也能识别） |
| 密码 | 该会话的专属 `mgw_` 密钥（必须启用会话；`mgk_` 不可用；轮换 / 停用后立即失效） |
| 发件人 | 任意合法邮箱；与某个已启用发件账号邮箱一致 → 固定用该账号，否则自动均衡；实际发出的 `From` 会改写为所选用账号邮箱，发件人显示名保留 |
| 限制 | 整封 ≤ 20 MB、附件总大小 ≤ 10 MB、收件人总数 ≤ 50、连接空闲 120 秒超时、认证失败 5 次断开；必须 AUTH 后才能 `MAIL FROM`（否则 530） |

网关把收到的 MIME 主题 / HTML / 纯文本 / 附件交给账号池发送，记录归属认证会话（`source="smtp"`），在「记录」页显示「SMTP 收信」并可按会话筛选。错误映射：参数 / 内容问题 `554` / `552`，额度与发送失败 `452` / `451`，未认证 `530`，认证失败 `535`。

---

## 7. 安全与限制

- **Key 不进仓库 / 日志 / 聊天**：`mgk_` 明文只在生成时显示一次，`mgw_` 明文只存在 `sessions.json`（0600）与会话接口响应里；日志只记名称与 `ak_` ID，不打印任何 Key 或授权码明文；界面与接口永不回传授权码。
- **最小权限**：临时 Key 按需勾选 scope、有效期尽量短（默认 60 分钟，最长 24 小时），用完让管理员吊销或等过期；`sessions:read` 能看到 `mgw_` 明文，按需授予。
- **不要暴露公网**：`18765` 是明文 HTTP、`2525` 是明文 SMTP；都只建议局域网 / Tailscale / WireGuard 内使用，不要把端口映射到公网；可以改 `bind` 为 `127.0.0.1` 或在设置里关闭。
- **会话停用 / 轮换 / 删除会立即吊销密钥**：HTTP 调用返回 401 `unauthorized`，SMTP 认证返回 535。
- **`mgk_` 不能管理临时 Key 本身**（防提权）：临时 Key 的新增 / 吊销 / 列表只在管理界面（`/api/agent-keys`，需飞牛登录态）完成。
- 所有发送都按你配置的授权码走对应邮箱官方 SMTP，不绕过服务商频率与额度限制；合理填写 `daily_limit`。