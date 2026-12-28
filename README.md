# 邮件网关（mail-gateway）for 飞牛 fnOS

原生 fnOS 服务应用（`.fpk`）：把**多个公共邮箱（163 / QQ / 139 等）的 SMTP 授权码集中成一个发信池**，对外暴露**一条发信 API**与一个**「邮箱式」SMTP 收信端口**。任何脚本或服务（青龙、Webhook Hub、监控告警、签到脚本……）或只支持 SMTP 发信的原生工具（如原生 BetterGI）只需要把请求/邮件交给它，不用再关心每个邮箱的授权码、额度与谁在发。

- 想从**指定邮箱**发？`from` 传邮箱地址 / 账号 ID / 账号名称（SMTP 收信时填的发件人邮箱与某个账号一致即固定用它）。
- 不指定？**自动均衡**：填了「每日额度」的账号按今日**剩余额度加权**（额度多的多发、少的少发）；没填额度的账号按已知额度账号的平均剩余参与；全都没填就**严格交替轮询**。发送失败自动**冷却**该账号并换下一个，最多尝试 `MAX_ATTEMPTS` 个。
- **每个接入方（会话）一个专属密钥**：BetterGI、Epic 领取、Webhook Hub 里的一个会话……都建一个「会话」，同一个会话下的多个脚本 / 定时任务共用一个 `mgw_` 密钥；每个会话都有**请求数 / 今日成功失败 / 累计成功失败 / 成功率 / 最近使用时间**统计，发送记录可按会话筛选，密钥可复制、轮换（旧密钥立即失效）、停用。
- **像邮箱一样接入（1.3.0）**：原生 [BetterGI](https://github.com/babalae/better-genshin-impact) 的「邮件通知」只支持 SMTP，现在把它的 SMTP 服务器填成 NAS、端口 `2525`、用户名填会话标识、密码填会话专属 `mgw_` 密钥即可——网关校验后帮你选账号、自动均衡并记账，BetterGI 侧不用改任何东西。
- 每个授权码（账号）和每个会话也都有**请求数 / 成功 / 失败 / 最近错误 / 最近使用时间**统计；另有发送历史（可按账号、成功/失败、会话筛选）。
- 纯 Python 3 标准库，**不依赖 Docker、不打包数据库**；管理界面接入**飞牛统一网关**（只走 Unix Socket，管理界面不占 TCP 端口、不需要访问令牌或密码），从飞牛桌面图标在飞牛 Web 弹窗打开，工具栏「独立页面」可在浏览器新标签页独立打开并复用飞牛登录态。

> 一句话：它是「**邮箱授权码风格的 API**」——把一堆授权码收进 NAS，然后用一条带密钥的 HTTP 接口代替它们。

---

## 功能特性

- **授权码池**：每个账号保存名称、发件邮箱、SMTP 服务器 / 端口 / 加密方式（SSL / STARTTLS / 不加密）、授权码、发件人显示名、每日额度、启用开关、备注。支持 **测试发送**（真实走一次 SMTP）；授权码过期时在「编辑」里粘贴新的即可，账号 ID 与统计不变。
- **会话（接入方，1.2.0 新增，页面逻辑参考 [webhook-hub](https://github.com/szjmhxd/webhook-hub) 的「会话」）**：一个会话 = 一个接入方（如 BetterGI、Epic 免费游戏领取、Webhook Hub 里的某个会话），会话标识形如 `bettergi`（字母 / 数字 / 中划线 / 下划线，1~40 字符），可填显示名称与备注。新建会话即生成一把专属 `mgw_` 密钥：明文保存在 `sessions.json`（0600），可在「会话」页随时复制；**轮换**会换新密钥（会话 ID、统计与历史继续累计）并让旧密钥立即失效；**停用**会话等同于停用它的密钥（停用 / 轮换 / 删除后的旧密钥再调用发信接口返回 401 `unauthorized`）；**删除**会话会连同密钥一起删除。同一会话下的多个脚本 / 定时任务共用一个密钥，请求统计（今日成功 / 失败、累计成功 / 失败、成功率、最近使用）与发信记录都归到该会话下。「记录」页可按会话筛选；「接入」页不再单独管理密钥列表，而是引导到「会话」页复制密钥。升级到 1.2.0 时，已有但没有会话归属的旧调用密钥会**自动迁移**成同名标识的会话（旧密钥继续有效，但库里只有哈希，界面上只显示前缀 `mgw_xxxx…` 并提示「轮换密钥」后才有可复制的新密钥）。
- **像邮箱一样用：SMTP 收信（1.3.0）**：内置一个轻量 SMTP 收信服务（默认 `0.0.0.0:2525`，可在「设置」里开关、改地址与端口并热生效），让只支持 SMTP 发信的工具把本网关当成一个普通邮箱：
  - **认证**：必须 `AUTH`（PLAIN / LOGIN）后才能发信，未认证 `MAIL FROM` 一律 `530`（不是开放中继）；密码必须是某个启用会话的专属 `mgw_` 密钥（轮换 / 停用后立即失效），用户名填会话标识（如 `bettergi`，也可填会话 ID 或 `bettergi@任意后缀`）；认证失败 `535`，连续失败 5 次断开。
  - **只明文、无 STARTTLS / SSL**：`EHLO` 只通告 `AUTH PLAIN LOGIN`、`SIZE 20971520`、`8BITMIME`，**故意不通告 STARTTLS**——BetterGI 内置的 MailKit 按端口选加密方式（465 强制 SSL、587 强制 STARTTLS、25 不加密、其它端口自动协商），所以端口填 2525 时看到服务器不支持 STARTTLS 会自动明文继续并认证；请只在局域网 / Tailscale 内开放，不要映射到公网。
  - **投递规则**：按 MIME 解析主题、HTML / 纯文本正文与附件（如 BetterGI 截图，附件总大小 ≤ 10 MB，整封 ≤ 20 MB），交给与 HTTP API 同一套账号池发送：`From` / `MAIL FROM` 的邮箱地址若是某个已启用的发件账号 → 按「指定邮箱」用该账号发；否则**自动均衡**（与 HTTP API 共用轮询位置、冷却、重试）。真正发出时 `From` 地址会改写成所选用账号的邮箱，发件人显示名保留。
  - **归属与记录**：记到认证所用会话名下（`source="smtp"`），计入会话的请求 / 成功 / 失败与今日计数；发送记录在「记录」页带「SMTP 收信」标记，可按会话筛选。上游发送失败返回 `451`（或额度用完 `452`、无可用账号等 `451`），参数 / 正文 / 附件问题返回 `552` / `554`（永久失败），不会生成成功记录。
  - 原生 BetterGI 的邮件通知字段：SMTP 服务器 = NAS 地址、SMTP 端口 = `2525`、SMTP 用户名 = 会话标识、SMTP 密码 / 授权码 = 会话专属 `mgw_` 密钥、发件人邮箱 / 名称任意（发件人邮箱若与某个账号一致则固定用该账号）、收件人邮箱 = 你的 QQ 邮箱。
- **给 Agent 的临时高权限 Key（1.1.0 新增，参考 [webhook-hub](https://github.com/szjmhxd/webhook-hub) 的临时 Key 设计）**：在「接入」页生成形如 `mgk_<8位ID>_<随机串>` 的临时 Key，填写用途 / 领取人、有效期（1~1440 分钟，默认 60）并勾选权限范围（`send`、`sessions:read/write`、`accounts:read/write`、`keys:read/write`、`logs:read`、`settings:read/write`）。完整明文只在生成时显示一次，库里只存 SHA-256；过期或被吊销立即失效（401 `agent_key_expired` / `agent_key_revoked`），缺权限返回 403 `forbidden`。列表展示生效中 / 已过期 / 已吊销、剩余时间、请求与成功 / 失败统计，可两步确认吊销；过期或吊销超过 30 天的记录在下次生成时自动清理。Agent 可拿它调用 `/api/agent/*` 管理账号、调用密钥、查看日志统计与读改设置，但**不能**管理临时 Key 本身（防止提权）。
- **两种发信模式**
  - **自动均衡**（不传 `from`）：平滑加权轮询（Smooth Weighted Round-Robin）。权重 = 今日剩余额度；未知额度的账号权重 = 已知额度账号的平均剩余；全部未知时权重都为 1 → 等价于严格交替轮询。只会选「启用、不在冷却、未超今日额度」的账号。
  - **指定邮箱**（传 `from`）：只用该账号发送，忽略额度与冷却，失败不切换（方便你知道到底是谁的问题）。
- **失败切换与冷却**：自动模式下某账号 SMTP 失败（连接失败 / 认证失败 / 超时）会记入统计、进入冷却（默认 5 分钟，可设 0 关闭）并立即换下一个账号；全部失败返回 502 并带每个账号的失败原因（`attempts`）。所有账号今日额度用完返回 429（每日 0 点按 `Asia/Shanghai` 自动重置当日计数）；全部在冷却返回 503。
- **统计**：按授权码统计（今日成功 / 今日失败 / 剩余额度 / 累计请求 / 成功 / 失败 / 成功率 / 最近使用 / 最近错误 / 连续失败 / 冷却截止）；按调用密钥统计（请求 / 成功 / 失败 / 最近使用）；总计（今日成功 / 今日失败 / 累计请求 / 成功 / 失败 / 已知剩余额度）。发送历史最多保留 5000 行（超 4 MB 自动轮转裁剪）。
- **调用密钥**：`mgw_` + 32 位十六进制；服务端按 SHA-256 校验，1.2.0 起每把密钥归属一个**会话**（接入方）来管理：会话页可复制明文、轮换、启停、删除；请求头 `X-API-Key` 或 `Authorization: Bearer`。发信请求实际使用的会话会记进发送历史（`session` 字段）。
- **邮件能力**：纯文本 `text` + HTML `html`（同时给则生成 multipart/alternative）、多收件人 `to` / `cc` / `bcc`（字符串、逗号分隔或数组，总数 ≤ 50）、附件 `attachments`（Base64，也接受 `data:...;base64,` 前缀，总大小 ≤ 10 MB）、`from_name` 发件人显示名、UTF-8 主题 / 文件名自动 RFC 2047 编码。SMTP 超时 20 秒，每次尝试独立连接。
- **管理界面（Apple HIG 风格）**：系统字体栈、语义色、浅色 / 深色跟随系统、≥900px 左侧边栏、窄屏底部标签栏、44px 触控热区；对比度经 `apple-design/scripts/contrast.mjs` 校验（浅色 / 深色全部 ≥ 4.5:1），不加载任何外链字体 / 脚本 / 图片。
- **两种访问方式**
  - 管理界面与 `/api/v1/*`、`/api/agent/*`：走**飞牛统一网关**（`/app/mail-gateway`，unix socket `app.sock`），登录态由飞牛校验，应用不需要访问令牌或密码。
  - 独立发信 API 端口（默认 `0.0.0.0:18765`，需要调用密钥）：方便青龙 / 脚本 / 其他设备直接 HTTP 调用；端口、监听地址、开关都能在「设置」里热改，也可以直接关掉（关闭后仍可经飞牛网关调用 `/app/mail-gateway/api/v1/send`）。`mgw_` 调用密钥与 `mgk_` 临时高权限 Key 都可以在这个端口用。

## 图形化管理界面

装好后在飞牛桌面点击 **邮件网关** 图标即可在飞牛 Web 弹窗里打开；工具栏「刷新 / 独立页面打开」随时可用。截图使用演示数据（邮箱已脱敏）。

**接入方式（为什么不用端口、不用令牌、不会丢样式）**

- 管理界面只监听飞牛统一网关的 Unix Socket（`$TRIM_APPDEST/app.sock`、`$TRIM_PKGVAR/app.sock`），manifest 里不写 `service_port`；界面本身没有任何 TCP 端口，也没有访问令牌或额外密码，登录态由飞牛校验（与 [xiaomi-camera-viewer](https://github.com/szjmhxd/xiaomi-camera-viewer)、[fnos-port-manager](https://github.com/szjmhxd/fnos-port-manager) 一致）。
- 飞牛桌面弹窗打开的是**无尾斜杠**地址 `/app/mail-gateway`。相对路径的 `app.css` / `app.js` / `favicon.svg` 会被浏览器解析到 `/app/` 下而 404，出现「页面无样式、图标超大、按钮无响应」。1.0.1 起服务端返回 `index.html` 时自动注入 `<base href="/<前缀>/">`（`cmd/main` 导出 `MAIL_GATEWAY_BASE_PATH=/app/mail-gateway`；未设置时按请求路径前缀推断），CSP 的 `base-uri` 为 `'self'`，静态资源 404 会写 WARN 日志。做法与 [epic-claimer-fpk v1.3.0](https://github.com/szjmhxd/epic-claimer-fpk/releases/tag/v1.3.0) 的修复相同。
- 工具栏「独立页面打开」用 `location.origin + BASE + hash` 拼出网关绝对地址，同样免端口、免令牌。
- 额外监听的只有两个需要密钥的端口：独立发信 API 端口（默认 18765，`mgw_` / `mgk_` 密钥）和 1.3.0 新增的 SMTP 收信端口（默认 2525，会话专属 `mgw_` 密钥；只在局域网 / Tailscale 内使用），两者都能在「设置」里改或关掉。

| 概览 · 浅色 | 概览 · 深色 |
| --- | --- |
| ![概览-浅色](docs/screenshots/overview-desktop-light.png) | ![概览-深色](docs/screenshots/overview-desktop-dark.png) |
| **会话（接入方与专属发信密钥，1.2.0）** | **会话 · 深色** |
| ![会话](docs/screenshots/sessions-desktop-light.png) | ![会话-深色](docs/screenshots/sessions-desktop-dark.png) |
| **新建会话** | **手机宽度** |
| ![新建会话](docs/screenshots/session-sheet-desktop-light.png) | ![手机宽度-会话](docs/screenshots/sessions-mobile-light.png) |
| **账号（发件池）** | **添加邮箱账号** |
| ![账号](docs/screenshots/accounts-desktop-light.png) | ![添加账号](docs/screenshots/account-sheet.png) |
| **记录（按会话筛选）** | **接入（API 说明，密钥改在「会话」页）** |
| ![记录-按会话筛选](docs/screenshots/logs-session-desktop-light.png) | ![接入](docs/screenshots/api-desktop-light.png) |
| **设置（端口、SMTP 收信、均衡与快速发信）** | **手机宽度** |
| ![设置](docs/screenshots/settings-desktop-light.png) | ![手机宽度](docs/screenshots/overview-mobile-light.png) ![手机宽度-会话](docs/screenshots/sessions-mobile-light.png) |
| **像邮箱一样接入（SMTP 收信，1.3.0）** | **SMTP 收信 · 深色** |
| ![SMTP 收信](docs/screenshots/api-smtp-desktop-light.png) | ![SMTP 收信-深色](docs/screenshots/api-smtp-desktop-dark.png) |
| **SMTP 收信端口设置** | **设置 · 手机宽度** |
| ![SMTP 设置](docs/screenshots/settings-smtp-desktop-light.png) | ![设置-手机宽度](docs/screenshots/settings-mobile-light.png) |

**临时高权限 Key（给 Agent 用，1.1.0）**

| 临时 Key 列表（生效中 / 已过期 / 已吊销） | 生成临时 Key（用途、有效期、权限范围） |
| --- | --- |
| ![临时高权限 Key](docs/screenshots/api-agent-desktop-light.png) | ![生成临时 Key](docs/screenshots/api-agent-sheet-desktop-light.png) |
| **生成成功：明文只显示一次** | **深色模式** |
| ![临时 Key 已生成](docs/screenshots/api-agent-reveal.png) | ![临时 Key 深色](docs/screenshots/api-agent-desktop-dark.png) |

| 页面 | 能做什么 |
| --- | --- |
| **概览** | 今日成功 / 失败、可用账号、已知剩余额度、累计请求；发信 API、**SMTP 收信（邮箱式，1.3.0）**与管理界面接入状态（运行中 / 预览模式 / 未开启 / 未运行）；各账号就绪 / 冷却中 / 今日额度已用完 / 已停用状态与今日用量进度条；最近 8 条发送结果 |
| **账号** | 账号卡片（授权码是否已保存、今日用量进度、累计成功 / 失败 / 成功率 / 最近使用、最近错误）；添加 / 编辑（弹层表单，保存按钮固定在底部）、启用开关、**测试发送**（填收件人真实发一封）、两步确认删除 |
| **会话**（1.2.0） | 接入方列表：头像首字母、显示名称、启用 / 已停用徽章、会话标识、创建时间与备注；专属 `mgw_` 密钥行（可一键**复制密钥**；从旧版本迁移、只存过哈希的会话显示前缀 `mgw_xxxx…` 并提示轮换），下方提示该会话作 SMTP 登录时的用户名（标识）/ 密码（同专属密钥）；今日成功 / 失败、累计成功 / 失败、成功率、最近使用；操作：查看记录（跳到记录页并只显示该会话）、编辑（标识 / 名称 / 备注 / 启用）、轮换密钥（两步确认，旧密钥立即失效）、启用开关、删除（两步确认，连同密钥一起删除）；右上角「新建会话」弹层（标识、显示名称、备注、启用开关，新建即生成密钥） |
| **记录** | 全部 / 成功 / 失败分段筛选 + 按账号下拉筛选 + **按会话下拉筛选**；每条显示主题、时间、脱敏后的发件人 → 收件人、耗时、结果，以及所属会话（`· 会话 BetterGI`）；SMTP 收信发来的记录标「SMTP 收信」；失败原因红字展示；「自动均衡 · 尝试了 N 个账号」提示；「加载更多」最多到 1000 条 |
| **接入** | 发信接口地址与运行状态、两种发信方式说明、自动均衡 / 指定邮箱两条可一键复制的 `curl` 示例、请求字段表、响应示例与错误码说明；**发信密钥按会话管理**卡片（引导到「会话」页复制专属密钥，不再单独列密钥）；**像邮箱一样接入（SMTP 收信，1.3.0）**：SMTP 收信状态、服务器 / 端口 / 加密（明文）/ 用户名 / 密码 / 发件人六项参数、可直接照填的**原生 BetterGI 邮件通知**配置示例与说明；**临时高权限 Key**：给 Agent 用的 `mgk_` 临时 Key（用途 / 领取人、有效期、权限范围勾选、明文只显示一次、状态与吊销、调用示例） |
| **设置** | 独立 API 端口开关 / 监听地址 / 端口 / 对外访问地址；**SMTP 收信端口（像邮箱一样接入）**：开关、监听地址、端口（默认 2525，与 API 端口相同会被拦截）；失败冷却分钟数与单次最多尝试账号数；保存后立即生效（端口会热重启）；**快速发信测试**（可选自动均衡或指定账号） |

## 安装与首次使用

1. 到 [Releases](../../releases) 下载 `mail-gateway_<版本>_all.fpk`（同时兼容 x86 与 ARM），校验 `SHA256SUMS.txt`。
2. fnOS 应用中心 → **手动安装** → 选择 `.fpk`。安装完成后会自动创建 `/usr/local/bin/mail-gateway` 命令行入口，并生成默认配置 `/var/apps/mail-gateway/var/mail-gateway.env`。
3. 在飞牛桌面点击 **邮件网关**，进入「**账号**」页 → **添加账号**：
   - 163 邮箱：SMTP `smtp.163.com`，端口 `465`，加密 `SSL/TLS`，授权码来自 163 网页版「设置 → POP3/SMTP/IMAP → 开启 SMTP 服务 → 授权码」（约 180 天有效）。「每日额度」按你账号等级填（例如 50），不清楚先填 0。
   - QQ 邮箱：`smtp.qq.com`，`465`，`SSL/TLS`，授权码来自 QQ 邮箱「设置 → 账号 → POP3/IMAP/SMTP 服务 → 生成授权码」。QQ 邮箱要求 `From` 与登录账号一致（本应用默认如此）。
   - 139 邮箱：`smtp.139.com`，`465`，`SSL/TLS`。
   - 保存后点该账号的「**测试发送**」填自己的 QQ 邮箱收一封，确认授权码可用。
4. 进入「**会话**」页 → **新建会话**（如 `bettergi`、`qinglong`）→ 生成专属 `mgw_` 密钥，点「复制密钥」保存好；同一会话下的多个脚本 / 定时任务共用这一把。
   - 需要让 Agent 临时帮你改账号 / 改会话 / 查日志时：在「**接入**」页「**临时高权限 Key**」→「生成临时 Key」→ 填用途、有效期、勾选权限范围 → 复制一次性显示的 `mgk_…` 发给它；用完点「吊销」或等它过期。
5. 用 `curl` 或脚本调用 `http://<飞牛局域网/Tailscale IP>:18765/api/v1/send`（或在「设置」里换端口 / 关掉端口，改走飞牛网关地址 `http://<飞牛地址>/app/mail-gateway/api/v1/send`）。
6. 只支持 SMTP 发信的工具（如**原生 BetterGI**）：在「会话」页建一个会话（如 `bettergi`）并复制明文密钥 → 在 BetterGI「设置 → 通知 → 邮件通知」填：SMTP 服务器 = NAS 局域网或 Tailscale IP（如 `100.100.10.77`）、SMTP 端口 = `2525`、SMTP 用户名 = 会话标识（如 `bettergi`）、SMTP 密码 / 授权码 = 该会话的 `mgw_` 密钥、收件人 = 你的 QQ 邮箱，加密选项保持默认不勾（本网关在 2525 只提供明文，BetterGI 会自动明文认证）。发完后到「记录」页能看到一条带「SMTP 收信」标记的成功记录。

> 以 163 发 QQ 为例：先在账号里添加 163（授权码）和 QQ（授权码），QQ 免费额度比 163 高时把 163 的每日额度填小、QQ 填大，不传 `from` 的请求就会自动按剩余额度倾斜；不知道额度就留 0，会按账号交替轮询。

## 发信 API

### 基础信息

| 项目 | 说明 |
| --- | --- |
| 独立端口地址（默认） | `http://<NAS IP>:18765`（局域网 / Tailscale；`API_BIND` 默认 `0.0.0.0`，可在设置里改 `127.0.0.1` 或关闭） |
| 飞牛网关地址 | `http://<飞牛地址>/app/mail-gateway`（飞牛登录态校验，免 Key；也可带 Key 以便计入密钥统计） |
| 鉴权（独立端口必填） | `X-API-Key: mgw_…` 或 `Authorization: Bearer mgw_…`；带 `send` 权限的 `mgk_…` 临时高权限 Key 也可调用（同样需要请求头） |
| 请求格式 | `Content-Type: application/json` 或 `application/x-www-form-urlencoded`（表单里数组字段可用逗号分隔） |
| 请求体上限 | 16 MB（附件总大小 ≤ 10 MB） |
| 字符集 | UTF-8 |

### `POST /api/v1/send` — 发送一封邮件

请求字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `to` | 是 | 收件人：字符串、逗号分隔字符串或数组（别名 `recipient` / `recipients`） |
| `subject` | 是 | 主题，最长 500 字符 |
| `text` | 二选一 | 纯文本正文 |
| `html` | 二选一 | HTML 正文；`text` 与 `html` 至少填一个 |
| `from` | 否 | 指定发件账号：邮箱地址 / 账号 ID / 账号名称（大小写不敏感；别名 `account` / `from_account` / `from_email`）。不传则**自动均衡** |
| `from_name` | 否 | 发件人显示名（不传时用账号里保存的发件人显示名） |
| `cc` / `bcc` | 否 | 抄送 / 密送，格式同 `to`；`to + cc + bcc` 总数 ≤ 50 |
| `attachments` | 否 | 数组，每项 `{ "filename": "a.pdf", "content_base64": "JVBERi0…", "content_type": "application/pdf" }`；`content_base64` 也接受 `data:application/pdf;base64,…` 形式（别名 `content`）；总大小 ≤ 10 MB |

示例 1 · 自动均衡（推荐给通知脚本用）：

```bash
curl -X POST "http://100.100.10.77:18765/api/v1/send" \
  -H "X-API-Key: mgw_你的调用密钥" \
  -H "Content-Type: application/json" \
  -d '{"to":"you@qq.com","subject":"服务器告警","text":"磁盘使用率 92%","html":"<p>磁盘使用率 <b>92%</b></p>"}'
```

示例 2 · 指定从某个邮箱发出：

```bash
curl -X POST "http://100.100.10.77:18765/api/v1/send" \
  -H "X-API-Key: mgw_你的调用密钥" \
  -H "Content-Type: application/json" \
  -d '{"from":"notice@163.com","to":["a@qq.com","b@qq.com"],"subject":"每日报告","text":"详见正文"}'
```

示例 3 · 带附件 + 抄送（表单方式，适合不容易发 JSON 的脚本）：

```bash
curl -X POST "http://100.100.10.77:18765/api/v1/send" \
  -H "X-API-Key: mgw_你的调用密钥" \
  --data-urlencode "to=you@qq.com" \
  --data-urlencode "cc=other@qq.com" \
  --data-urlencode "subject=日报" \
  --data-urlencode "text=见附件" \
  --data-urlencode "attachments={\"filename\":\"report.txt\",\"content_base64\":\"aGVsbG8=\"}"
```

成功响应（HTTP 200）：

```json
{
  "ok": true,
  "id": "s_3f8a1c2d9e",
  "mode": "auto",
  "account": {"id": "a_1b2c3d4e", "name": "163 主号", "email": "notice@163.com"},
  "message_id": "<20261225183000.1234@163.com>",
  "attempts": [
    {"account_id": "a_1b2c3d4e", "account_name": "163 主号", "account_email": "notice@163.com", "ok": true, "error": "", "ms": 860}
  ],
  "quota": {"daily_limit": 50, "today_ok": 3, "remaining": 47}
}
```

- `mode`：`auto`（自动均衡）或 `fixed`（指定邮箱）。
- `attempts`：按顺序列出本次尝试过的每个账号及结果（自动模式失败切换时会有多条，例如第一条 `ok:false`、第二条 `ok:true`）。
- `quota`：最终成功账号的今日额度情况；`daily_limit` 为 0 时 `remaining` 为 `null`（不限 / 未知）。

错误响应 `{ "ok": false, "code": "...", "error": "...", "message": "..." }`：

| HTTP | `code` | 含义 / 处理 |
| --- | --- | --- |
| 400 | `bad_request` | 参数错误（缺收件人 / 主题 / 正文、地址非法、附件无效或超限、超过 50 个收件人等），`error` / `message` 有具体原因 |
| 400 | `account_not_found` | `from` 指定的账号不存在（自动模式下找不到会 `bad_request`） |
| 400 | `account_disabled` | `from` 指定的账号已停用 |
| 401 | `unauthorized` | 缺少或无效的 `X-API-Key`（独立端口） |
| 401 | `agent_key_expired` / `agent_key_revoked` | 用的是 `mgk_` 临时高权限 Key，但已过期 / 已被吊销 |
| 403 | `forbidden` | `mgk_` 临时高权限 Key 没有本次操作需要的权限（`error` 里写明缺哪个 scope） |
| 404 | `not_found` | 路径不存在；管理接口只在飞牛网关（或 `--web` 预览）可见，独立端口不可见 |
| 413 | `payload_too_large` | 请求体超过 16 MB |
| 429 | `quota_exhausted` | 所有启用账号今日额度都已用完，次日 00:00 自动重置 |
| 502 | `send_failed` | 尝试过的账号全部发送失败；响应里带 `attempts`（每个账号的 `error`）与 `id`，历史里也有记录 |
| 503 | `no_account` | 还没有配置任何启用的发件账号 |
| 503 | `all_cooldown` | 所有账号都在失败冷却中，`message` 会提示大约多少秒后可重试（冷却时长可在设置里改，0 = 不冷却） |

### 像邮箱一样接入：SMTP 收信（1.3.0）

有些工具只支持 SMTP 发信（原生 BetterGI 的邮件通知就是，内置 MailKit），不能发 HTTP 请求。本网关于是也监听一个 SMTP 收信端口，把它当普通邮箱填即可：

| 项目 | 值 |
| --- | --- |
| 服务器 | NAS 的局域网 / Tailscale IP（如 `100.100.10.77`；默认监听 `0.0.0.0`，可在设置里改 `SMTP_BIND`） |
| 端口 | `2525`（默认，设置里可改 `SMTP_PORT` 或关闭 `SMTP_ENABLED=0`） |
| 加密 | 无（明文，不提供 SSL / STARTTLS；请只在局域网 / Tailscale 内使用，不要把 2525 映射到公网） |
| 认证 | 必须认证：`AUTH PLAIN` 或 `AUTH LOGIN`；未认证 `MAIL FROM` 返回 `530`，不做开放中继；同一连接认证失败 5 次后 `421` 断开 |
| 用户名 | 会话标识（如 `bettergi`；也可填会话 ID、`bettergi@任意后缀` 或留空）；填反了（密钥当用户名）也能识别 |
| 密码 | 该会话的专属 `mgw_` 密钥（必须是启用会话的密钥；`mgk_` 临时 Key 不可用；轮换或停用后立即失效） |
| 发件人 | 任意；若邮件 `From` 或 `MAIL FROM` 的邮箱与某个**已启用发件账号**的邮箱一致 → 固定用该账号发送，否则自动均衡（与 HTTP API 共用轮询位置、冷却、失败重试） |
| 限制 | 整封邮件 ≤ 20 MB，附件总大小沿用 10 MB，收件人总数 ≤ 50，连接空闲 120 秒超时 |

原生 BetterGI 的「设置 → 通知 → 邮件通知」就这样填：SMTP 服务器 `100.100.10.77`、SMTP 端口 `2525`、SMTP 用户名 `bettergi`、SMTP 密码 = 会话专属密钥、From Email 任意、To Email 你的 QQ 邮箱。BetterGI 按 MailKit 规则：非 465/587/25 端口进入 Auto，发现服务器不提供 STARTTLS 会自动明文继续，然后看到 `AUTH PLAIN LOGIN` 用用户名 / 密码认证，发完 `QUIT`。（若把 BetterGI 的端口误填成 465 或 587，MailKit 会强制要求 SSL / STARTTLS 而失败——请用 2525。）

网关处理流程：解析主题、HTML / 纯文本正文与附件（BetterGI 的截图 `screenshot.jpg` 作为附件保留），交给账号池发送，成功返回 `250 2.0.0 Ok: queued as <发送记录 id>`；发送记录归属到认证所用会话名下（`source="smtp"`），在「记录」页显示「SMTP 收信」标记并可按会话筛选。

SMTP 错误与 HTTP 错误对应：参数 / 邮件内容问题（缺正文、附件过大等）→ `554 5.6.0` / `552`，额度和全部失败（429 / 502 / 503）→ `452 4.3.1` / `451 4.3.0`（可稍后重试），未认证 → `530 5.7.0`，认证失败 → `535 5.7.8`。没有正文的邮件按「无正文」拒绝（`554`），不会产生发送记录。

Python 快速验证（把 `<会话标识>`、`<会话专属密钥>` 换成真实值）：

```python
import smtplib
from email.message import EmailMessage
from email.utils import formatdate

msg = EmailMessage()
msg["From"] = "bettergi@example.com"   # 任意；与账号邮箱一致则固定用该账号
msg["To"] = "you@qq.com"
msg["Subject"] = "SMTP 收信测试"
msg["Date"] = formatdate(localtime=True)
msg.set_content("这是一封经 SMTP 收信端口转发的测试邮件")

with smtplib.SMTP("100.100.10.77", 2525, timeout=20) as s:
    s.ehlo()
    s.login("<会话标识>", "<会话专属密钥>")
    s.send_message(msg)
```

### 其他接口

| 接口 | 鉴权 | 说明 |
| --- | --- | --- |
| `GET /api/health` | 否 | `{ "ok": true, "app": "mail-gateway", "version": "1.3.0" }` |
| `GET /api/v1/accounts` | 独立端口需 Key | 账号列表（不含授权码）与当前统计日；`mgk_` 需 `accounts:read` |
| `GET /api/v1/stats` | 独立端口需 Key | 总计、按账号统计、按密钥统计、已知剩余额度；`mgk_` 需 `logs:read` |

管理接口（仅飞牛网关 / `--web` 预览可见，界面自己在用）：`GET /api/overview`、`GET|POST /api/accounts`、`POST|PUT|DELETE /api/accounts/<id>`、`POST /api/accounts/<id>/test`、`GET|POST /api/sessions`、`POST|PUT /api/sessions/<id>`、`POST /api/sessions/<id>/toggle`、`POST /api/sessions/<id>/rotate`、`DELETE /api/sessions/<id>`、`GET|POST /api/keys`（旧版调用密钥接口，新建时会自动建一个同名会话）、`POST /api/keys/<id>/toggle`、`DELETE /api/keys/<id>`、`GET /api/logs?limit=&account=&status=&session=`、`GET|POST /api/settings`、`POST /api/actions/send`、`GET|POST /api/agent-keys`、`POST /api/agent-keys/<id>/revoke`。

`GET /api/overview` 从 1.3.0 起多一个 `smtp` 状态对象（与 `api` 同构：`enabled / bind / port / running / preview / error`）；`GET|POST /api/settings`（以及对应 Agent settings 接口）的请求与响应包含 `smtp_enabled`、`smtp_bind`、`smtp_port` 与 `smtp` 状态。

**会话接口（v1.2.0）**

- `GET /api/sessions` → `{ok, sessions: [...]}`；每个会话含 `id`（`c_xxxxxxxx`）、`name`（会话标识，如 `bettergi`）、`display_name`、`remark`、`enabled`、`key_id`、`key_prefix`、`key`（专属 `mgw_` 明文，旧版迁移来的为空串）、`key_available`、`created_at`、`updated_at`、`stats{requests, ok, failed, today_ok, today_failed, last_used_at}`。
- `POST /api/sessions` body `{name, display_name?, remark?, enabled?}` → `{ok, item}`（`item.key` 即新生成的专属密钥）；`name` 必须匹配 `^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$`，重名返回 409 `session_exists`。
- `POST|PUT /api/sessions/<id>`（`<id>` 可用会话 ID 或会话标识）body 可含 `name` / `display_name` / `remark` / `enabled`（改 `name` 会同步改名绑定的调用密钥记录，统计与历史不受影响）。
- `POST /api/sessions/<id>/toggle` body `{enabled}`；`POST /api/sessions/<id>/rotate` 生成新密钥（记录 ID 不变，旧密钥立即失效）；`DELETE /api/sessions/<id>` 连同专属密钥与统计一起删除。
- `GET /api/logs?session=<会话 ID 或标识>` 只返回该会话的记录；会话不存在时返回空数组。
- SMTP 收信登录也按会话：用户名可填会话标识 / 会话 ID / `标识@任意后缀`（或留空），密码必须是该会话启用中的专属 `mgw_` 密钥；认证成功后发送记录与统计都归到该会话名下（`source="smtp"`），详见上文「像邮箱一样接入：SMTP 收信」。

**旧版调用密钥自动迁移**：首次以 1.2.0 启动时，`api-keys.json` 里还没有归属会话的密钥会各自生成一个同名标识的会话（名称里的空格等非法字符替换成 `-`，重名加 `-2` 后缀），`key_available=false`、`key` 为空，`display_name` 与启停状态沿用旧密钥名称与状态。旧密钥**继续有效**，调用方无需改动；但因为旧版只存了哈希，界面上只显示前缀，需要「轮换密钥」后才有可复制的新明文（轮换后旧明文立即失效，调用方要换成新密钥）。

### 临时高权限 API（`/api/agent/*`，给 Agent 用）

> 完整 Agent 接入手册（给其他对话 / Agent 直接看）：**[docs/agent-api.md](docs/agent-api.md)** —— 含临时 Key 生成与权限范围、全部 `/api/agent/*` 接口字段与示例、`mgw_` 会话密钥、SMTP 收信（BetterGI）用法、错误码与安全限制。

用「接入」页生成的 **`mgk_…` 临时高权限 Key** 鉴权（请求头 `X-API-Key: mgk_…` 或 `Authorization: Bearer mgk_…`）；飞牛统一网关地址与独立 API 端口 `18765` 都可用。完整明文只在生成时返回一次；每次成功鉴权都会累计该 Key 的请求数与最近使用时间。

| 接口 | 需要的权限 | 说明 |
| --- | --- | --- |
| `GET /api/agent/me` | 任意有效 Key | 当前 Key 信息（名称、权限、过期时间、请求 / 成功 / 失败统计）、服务器时间与版本、可用权限目录 |
| `POST /api/agent/send` | `send` | 发信，请求字段与响应同 `/api/v1/send`；成功 / 失败计入该临时 Key 统计 |
| `GET /api/agent/accounts` | `accounts:read` | 账号列表、额度与状态（授权码不回传） |
| `POST /api/agent/accounts` | `accounts:write` | 新增账号 |
| `POST|PUT /api/agent/accounts/<id>` | `accounts:write` | 修改账号（授权码留空表示不修改） |
| `DELETE /api/agent/accounts/<id>` | `accounts:write` | 删除账号 |
| `POST /api/agent/accounts/<id>/test` | `accounts:write` | 用指定账号真实发一封测试邮件 |
| `GET /api/agent/sessions` | `sessions:read` | 会话（接入方）列表、专属密钥明文与统计（`sessions:read` 能看到并复制 `mgw_` 密钥，按需授予） |
| `POST /api/agent/sessions` | `sessions:write` | 新建会话（同时生成专属 `mgw_` 密钥，响应里返回明文） |
| `POST|PUT /api/agent/sessions/<id>` | `sessions:write` | 修改会话（`name` / `display_name` / `remark` / `enabled`） |
| `POST /api/agent/sessions/<id>/toggle` | `sessions:write` | 启用 / 停用会话（等同启停其密钥） |
| `POST /api/agent/sessions/<id>/rotate` | `sessions:write` | 轮换会话密钥（旧密钥立即失效，响应返回新明文） |
| `DELETE /api/agent/sessions/<id>` | `sessions:write` | 删除会话及其专属密钥 |
| `GET /api/agent/keys` | `keys:read` | 旧版 `mgw_` 调用密钥列表与统计（不含明文） |
| `POST /api/agent/keys` | `keys:write` | 旧版：新建 `mgw_` 调用密钥（同时自动建同名会话，明文只在创建响应里返回一次） |
| `POST /api/agent/keys/<id>/toggle` | `keys:write` | 启用 / 停用调用密钥（同步启停其会话） |
| `DELETE /api/agent/keys/<id>` | `keys:write` | 删除调用密钥（同步删除其会话） |
| `GET /api/agent/logs?limit=&account=&status=&session=` | `logs:read` | 发送历史（`session` 为会话 ID 或会话标识，可用于按会话筛选） |
| `GET /api/agent/stats` | `logs:read` | 汇总、按账号、按调用密钥统计 |
| `GET /api/agent/settings` | `settings:read` | 网关设置、API 端口状态与 SMTP 收信端口状态（`smtp`） |
| `POST /api/agent/settings` | `settings:write` | 修改设置（端口变更会立即热重启独立 API 端口 / SMTP 收信端口；可传 `smtp_enabled` / `smtp_bind` / `smtp_port`） |

```bash
curl "http://100.100.10.77:18765/api/agent/me" -H "X-API-Key: mgk_你的临时Key"
curl -X POST "http://100.100.10.77:18765/api/agent/send" \
  -H "X-API-Key: mgk_你的临时Key" -H "Content-Type: application/json" \
  -d '{"to":"you@qq.com","subject":"告警","text":"磁盘使用率 92%"}'
```

临时 Key 本身只能在飞牛网关登录态下管理（`/api/agent-keys`），`mgk_` Key 无法创建 / 吊销临时 Key。

## 均衡算法细节

1. 候选账号 = 启用 + 不在冷却 + （`daily_limit > 0` 时 `today_ok < daily_limit`）。
2. 权重：`daily_limit > 0` → `max(1, daily_limit - today_ok)`（今日额度已满的账号已在第 1 步排除）；`daily_limit == 0` → 所有已知额度账号剩余额度的平均值（至少 1），若没有任何已知额度账号则为 1。
3. 选号使用平滑加权轮询（与 nginx smooth weighted round-robin 相同）：维护每个账号的 `current += weight`，选 `current` 最大者并把它的 `current -= 总权重`。效果是额度 30 : 10 的两个账号会按 3 : 1 均匀穿插，而不是先连续发 30 封再轮到另一个。
4. 所有账号额度都为 0（未知）时权重全是 1，选号退化为**严格交替轮询** `A → B → C → A …`。
5. 发送失败：该账号 `consecutive_fail + 1`、写入冷却截止时间（`COOLDOWN_MINUTES`），自动模式下立刻换下一个候选，最多尝试 `MAX_ATTEMPTS` 个账号；任何一次成功即返回成功，前面的失败都保留在 `attempts` 与历史里。
6. 指定邮箱模式：只选该账号，忽略额度与冷却，失败不切换（仍会记入统计与历史，并进入冷却供之后的自动模式参考）。
7. 跨天：任何读写统计的操作都会先检查日期，日期变化（启动脚本已设置 `TZ=Asia/Shanghai`）时清零所有账号与全局的「今日」计数，累计计数与历史保留。

## 配置与数据文件

数据目录 `/var/apps/mail-gateway/var/`：

| 文件 | 说明 |
| --- | --- |
| `mail-gateway.env` | 配置：`API_ENABLED=1`、`API_BIND=0.0.0.0`、`API_PORT=18765`、`SMTP_ENABLED=1`、`SMTP_BIND=0.0.0.0`、`SMTP_PORT=2525`、`COOLDOWN_MINUTES=5`、`MAX_ATTEMPTS=3`、`PUBLIC_URL=`（留空自动用访问域名 + 端口）。界面「设置」保存时同步写回并热生效；手动编辑后需重启应用 |
| `accounts.json` | 发件账号（含 SMTP 授权码原文，权限 600） |
| `api-keys.json` | 调用密钥（仅 `sha256` 哈希 + 前缀，权限 600） |
| `sessions.json` | 会话（接入方）：会话标识 / 显示名 / 备注 / 绑定的 `key_id` / **专属 `mgw_` 密钥明文**（用于在会话页复制，旧版迁移来的为空）/ 启停状态（权限 600，1.2.0 新增） |
| `agent-keys.json` | 临时高权限 Agent Key（仅 `sha256` 哈希 + 前缀、权限范围、创建 / 过期 / 吊销时间与请求统计，权限 600） |
| `stats.json` | 统计（含当日日期、各账号 / 各密钥（按会话）计数与今日成功 / 失败、冷却截止时间） |
| `history.jsonl` | 发送历史（每行一条 JSON；最多 5000 行，文件超过 4 MB 时裁剪旧记录） |
| `logs/mail-gateway.log`、`logs/lifecycle.log` | 运行日志与启停日志 |

所有数据文件均为原子写 + `0600` 权限。`--data-dir` 或环境变量 `MAIL_GATEWAY_DATA_DIR` 可改用其它数据目录（调试用），例如 `MAIL_GATEWAY_DATA_DIR=/tmp/mgw mail-gateway --daemon`。

## 命令行

安装后可直接使用 `/usr/local/bin/mail-gateway`：

```bash
mail-gateway status          # 查看守护进程是否运行（运行返回 0，未运行返回 3）
mail-gateway restart         # 重启服务
mail-gateway --version       # 打印版本
mail-gateway --web --web-port 18080   # 本地预览管理界面（前台运行，Ctrl+C 退出）
mail-gateway --daemon        # 前台以守护模式运行（日志打印到终端，调试用）
python3 /var/apps/mail-gateway/target/mail_gateway.py --data-dir /tmp/mgw --web   # 任意数据目录预览
```

## 安全说明（请务必阅读）

- **SMTP 授权码以原文保存在 `accounts.json`（0600，仅 root 可读）**：服务登录 SMTP 需要原文，无法只存哈希；请限制 NAS 的 SSH / 文件访问权限，不要把数据目录同步到公共位置。界面与接口永远不会回传授权码。
- **会话密钥（`mgw_`）明文保存在 `sessions.json`（0600，仅 root 可读）**：1.2.0 起为了让「会话」页能随时复制密钥，专属密钥明文与会话记录存在一起；`api-keys.json` 仍只存 SHA-256 用于校验。会话页仅经飞牛统一网关（需飞牛登录态）访问，接口不会在日志里打印明文；拿到会话明文等同于拿到发信权限，泄露后在会话页「轮换密钥」即可让旧密钥立即失效。
- **临时高权限 Key（`mgk_`）权限很大**（可增删账号、增删会话与密钥、改设置）：只发给需要临时维护的 Agent，按最小权限勾选 scope、有效期尽量短（默认 60 分钟，最长 24 小时），用完可在列表里吊销或等它过期；不要写进仓库、聊天记录或日志，也不要暴露到公网。`sessions:read` 可看到会话的 `mgw_` 密钥明文，按需授予。
- **独立 API 端口（18765）是明文 HTTP**，`X-API-Key` 会以明文经过网络：只建议在局域网 / Tailscale / WireGuard 等可信网络内使用，**不要直接映射到公网**；可把 `API_BIND` 改成 `127.0.0.1`（只允许本机）或在「设置」里关闭该端口，改走飞牛统一网关（由飞牛校验登录态）。
- **SMTP 收信端口（2525）是明文 SMTP，且必须认证后才可发信**：密码是本应用的会话专属 `mgw_` 密钥（不是你的邮箱授权码），认证失败 5 次断开；但仍然**只建议在局域网 / Tailscale 内使用，不要把 2525 映射到公网**（公网暴露会让人爆破或窃听会话密钥）。如果某会话密钥只用于 BetterGI 这类 SMTP 客户端，泄露后在会话页「轮换密钥」即可立即作废旧密码。
- **SMTP 收信按认证后的会话记账和限权**，不能像开放中继那样任意指定发件人：`From` 只能决定「像 HTTP 的 `from` 一样固定某个已启用账号」或「走自动均衡」，实际发出的 `From` 永远是账号池里已配置的邮箱，不会替任何人冒名发信。
- 管理界面经飞牛统一网关访问，没有额外密码；能登录飞牛同一用户体系的人都能打开（与摄像头回放台 / 飞牛小管家一致）。
- 本应用只做「按你配置的授权码通过该邮箱的官方 SMTP 发信」，不会绕过邮箱自身的频率与额度限制；请合理填写每日额度，避免账号被服务商风控。

## 从源码构建与测试

```bash
# 1. 单元测试（49 个，纯标准库，不需网络；FakeSMTP 替代真实 SMTP）
python -W ignore -m unittest discover -s tests

# 2. 前端语法检查 + 对比度校验（Apple HIG）
node --check vendor/app/ui/app.js
node C:/Users/szjm/.agents/skills/apple-design/scripts/contrast.mjs vendor/app/ui/app.css --tokens references/tokens.md

# 3. 打包 fpk（输出 dist/mail-gateway_<版本>_all.fpk 与 dist/SHA256SUMS.txt）
node scripts/build-fpk.mjs
node scripts/build-fpk.mjs --version 1.3.0 --platform all

# 4. 重新生成图标（需要 ffmpeg）
FFMPEG=/path/to/ffmpeg python scripts/make_icons.py
```

`scripts/icon_source.png` 由 `scripts/icon_source.svg` 用 Edge/Chrome headless 透明底栅格化（`--default-background-color=00000000 --window-size=1024,1024 --screenshot=...`）得到；`make_icons.py` 用 ffmpeg 的 lanczos 缩放到 64 / 256 并写入 `fpk/ICON.PNG`、`fpk/ICON_256.PNG`、`fpk/ui/images/icon_64.png`、`icon_256.png`。

## 设计参考与致谢

本项目为独立编写（Python 标准库 + 原生前端），**没有复制**以下项目的源码，但在产品与算法设计上参考了它们的公开做法，在此致谢：

| 项目 | 许可证 | 参考点 |
| --- | --- | --- |
| [tsfoni/SmartRelay](https://github.com/tsfoni/SmartRelay) | — | SMTP 负载均衡中继的思路：多上游账号池、按日额度跟踪并每日自动重置、额度耗尽用 `452` 拒绝、上游失败自动切换与冷却、结构化日志。本项目把它做成飞牛 fpk，并以 HTTP JSON API 为主要入口；1.3.0 又补回「邮箱式」SMTP 收信，方便只支持 SMTP 的客户端（如原生 BetterGI） |
| [oreste-abizera/smtp-relay-api](https://github.com/oreste-abizera/smtp-relay-api) | — | 「HTTP → SMTP 桥」的接口形态：用一条 HTTP 接口把邮件提交给后台 SMTP 池 |
| [knadh/smtppool](https://github.com/knadh/smtppool) | MIT | SMTP 连接池的工程实践（连接复用 / 超时 / 错误分类思路）；本项目为每次尝试新建短连接（单次请求量小、更简单可靠） |
| [szjmhxd/xiaomi-camera-viewer](https://github.com/szjmhxd/xiaomi-camera-viewer)、[szjmhxd/fnos-port-manager](https://github.com/szjmhxd/fnos-port-manager) | — | 飞牛 fpk 的打包结构、飞牛统一网关（`app.sock` + `gatewayPrefix` + iframe）接入方式、桌面弹窗与「独立页面打开」方式、Apple HIG 风格界面基座 |
| [szjmhxd/epic-claimer-fpk](https://github.com/szjmhxd/epic-claimer-fpk/releases/tag/v1.3.0) | — | v1.0.1 修复「桌面弹窗打开无样式」的做法：服务端注入 `<base href="/<前缀>/">`、`cmd/main` 导出 `*_BASE_PATH`、CSP `base-uri 'self'`、静态资源 404 记 WARN 日志、独立页面按钮用网关绝对地址 |
| [szjmhxd/webhook-hub](https://github.com/szjmhxd/webhook-hub) | — | v1.1.0「给 Agent 的临时高权限 Key」的设计参考：`/admin/agent-keys` 页的「用途 / 领取人 + 有效期（分钟）+ 权限范围勾选 + 明文只生成时展示一次 + 已生成列表（已过期状态）」交互，以及 `/api/agent/*` + scope 校验、`X-API-Key` / `Authorization: Bearer` 鉴权的接入约定；v1.2.0「会话（接入方）」页面逻辑的参考：以会话为主功能、每个会话一把专属密钥（可复制 / 轮换 / 停用）、卡片式列表 + 统计 + 记录按会话筛选 |

## 目录结构

```
mail-gateway/
├── vendor/app/
│   ├── mail_gateway.py          # 后端：账号池 / 均衡 / 发送 / 统计 / 历史 / 配置 / CLI
│   ├── mail_gateway_web.py      # Web 与 API 层：飞牛网关 unix socket、独立 API 端口、管理接口
│   ├── mail_gateway_smtp.py     # 1.3.0：邮箱式 SMTP 收信（AUTH PLAIN/LOGIN → 解析 MIME → 交给账号池）
│   └── ui/                      # 管理界面（index.html / app.css / app.js / favicon.svg）
├── fpk/
│   ├── manifest                 # appname=mail-gateway，platform=all，ctl_stop=true（无 service_port）
│   ├── ui/config                # 桌面入口：iframe + 统一网关 /app/mail-gateway
│   ├── ui/images/               # 桌面图标 64 / 256
│   ├── config/                  # privilege（run-as root）/ resource
│   ├── cmd/                     # main / install_* / upgrade_* / uninstall_*
│   └── wizard/                  # 安装与卸载向导
├── scripts/
│   ├── build-fpk.mjs            # 零依赖 fpk 打包器
│   ├── make_icons.py            # ffmpeg 缩放图标
│   ├── icon_source.svg / .png   # 图标源图（1024×1024 透明底）
├── tests/test_core.py           # 49 个 unittest
├── docs/screenshots/            # README 界面截图
├── docs/agent-api.md            # 给 Agent 的接入手册（临时 Key、/api/agent/*、SMTP 收信、示例）
├── AGENTS.md                    # 开发约定
└── LICENSE                      # MIT
```

## 更新记录

- **1.3.0**（2026-12-28）· 新增「邮箱式」SMTP 收信（`vendor/app/mail_gateway_smtp.py`，纯标准库）：默认监听 `0.0.0.0:2525`，`AUTH PLAIN / LOGIN` 必需（用户名 = 会话标识 / 会话 ID / `标识@后缀` / 空，密码 = 该会话的专属 `mgw_` 密钥；`mgk_` 不可用；未认证 `MAIL FROM` 返回 530，连续认证失败 5 次断开），只提供明文、故意不通告 STARTTLS，兼容原生 BetterGI（MailKit）的 Auto 加密协商；解析 MIME 主题 / HTML / 纯文本 / 附件（≤ 10 MB，整封 ≤ 20 MB），`From` 邮箱与某个已启用账号一致则固定该账号，否则与 HTTP API 共用自动均衡、冷却与重试；记录归属认证会话（`source="smtp"`），计入会话统计，「记录」页显示「SMTP 收信」并按会话筛选；新增配置项 `SMTP_ENABLED=1`、`SMTP_BIND=0.0.0.0`、`SMTP_PORT=2525`（`/api/settings`、`/api/overview` 与 Agent settings 均返回 `smtp` 状态；SMTP 与 API 端口相同会被拦截返回 400）；界面「概览 / 设置 / 接入 / 会话 / 记录」全面接入 SMTP 状态与原生 BetterGI 填法，设置页可开关、改地址与端口并热生效。新增 `SmtpInboundTests`（6 个：设置默认 / 校验 / 端口冲突、会话用户名变体校验、原始 EHLO/AUTH LOGIN/STARTTLS 502/530/550/535/503 协议会话、自动均衡 + 固定账号 + HTML/附件转发 + 会话统计与历史 + 451/554 失败、热改端口 / 关闭 / 恢复、管理接口 settings/overview 含 smtp），共 49 个测试。升级保留 `/var/apps/mail-gateway/var` 下全部数据（无新增数据文件）；安装脚本会往 `mail-gateway.env` 补上 `SMTP_*` 三项，局域网 / Tailscale 内默认可用 2525，无需手动改配置。
- **1.2.0**（2026-12-26）· 新增「会话（接入方）」：每个会话（如 BetterGI、Epic 免费游戏领取、Webhook Hub 的一个会话）一个专属 `mgw_` 发信密钥，同一会话下的多个脚本 / 定时任务共用一个；「会话」页可新建 / 编辑 / 复制密钥 / 轮换（旧密钥立即失效）/ 启停 / 删除，卡片展示今日成功失败、累计成功失败、成功率与最近使用；「记录」页可按会话筛选，每条记录带所属会话；「接入」页改为引导到「会话」页复制密钥；临时高权限 Key 新增 `sessions:read` / `sessions:write` 权限与 `/api/agent/sessions*` 接口，`/api/agent/logs` 支持 `session` 参数；`/api/overview` 增加 `sessions` 列表与 `summary.sessions`；每天 0 点同时清零会话的今日成功 / 失败计数。升级时已有调用密钥自动迁移成同名会话（旧密钥继续有效，需在会话页轮换后才有可复制的新明文）。新增 `SessionTests` 与 `AgentApiTests.test_session_api_admin_and_agent`（共 43 个测试）。升级保留 `/var/apps/mail-gateway/var` 下全部数据（新增 `sessions.json`）。
- **1.1.0**（2026-12-26）· 新增「给 Agent 的临时高权限 Key」：`mgk_` 临时 Key（用途 / 领取人、有效期 1~1440 分钟、权限范围勾选、明文只显示一次、库里只存 SHA-256、过期 / 吊销立即失效、列表状态与两步确认吊销）；新增 `/api/agent/*` 高权限接口（me / send / accounts / keys / logs / stats / settings，按 scope 授权），`/api/v1/send`、`/api/v1/accounts`、`/api/v1/stats` 也接受带对应权限的 `mgk_` Key；「接入」页新增临时 Key 区块与生成弹层。新增 `AgentKeyTests`、`AgentApiTests`（共 37 个测试）。升级保留 `/var/apps/mail-gateway/var` 下全部数据（新增 `agent-keys.json`）。

- **1.0.1**（2026-12-26）· 修复：在飞牛桌面弹窗打开后页面无样式、favicon 变成巨大黑图、按钮无响应（无尾斜杠地址 `/app/mail-gateway` 导致 `app.css` / `app.js` / `favicon.svg` 相对路径 404）。服务端返回 HTML 时注入 `<base href="/app/mail-gateway/">`，`cmd/main` 导出 `MAIL_GATEWAY_BASE_PATH`，CSP `base-uri` 改为 `'self'`，静态资源 404 写 WARN 日志；工具栏按钮改名「独立页面打开」并改用网关绝对地址打开。新增 `GatewayPrefixTests`（网关无尾斜杠入口 base 注入与资源 200、根预览 `<base href="/">`、404 WARN、环境变量优先），测试共 27 个。升级保留 `/var/apps/mail-gateway/var` 下全部数据。
- **1.0.0**（2026-12-25）· 首个版本：多邮箱授权码池、自动均衡（按剩余额度加权平滑轮询 / 未知额度严格交替）、指定邮箱发送、失败切换与冷却、`mgw_` 调用密钥与按密钥统计、发送历史、Apple HIG 管理界面、飞牛统一网关接入、fpk 打包。

## License

[MIT](LICENSE) © 2026 十早九木 (szjmhxd)