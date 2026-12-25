# AGENTS.md — fnos-mail-gateway 开发约定

## 项目定位
- fnOS 原生 fpk：`appname=mail-gateway`、`platform=all`、`ctl_stop=true`、`os_min_version=1.1.3100`、`config/privilege` run-as root、`desktop_uidir=ui`、`desktop_applaunchname=mail-gateway.main`。manifest **不要写 `service_port` / `checkport`**（写了会占端口）。
- 纯 Python 3 标准库，不依赖 Docker、不打包任何第三方包；后端 `vendor/app/mail_gateway.py`（账号池 / 均衡 / 统计 / 历史 / 配置），Web 与 API 层 `vendor/app/mail_gateway_web.py`。
- 入口：`python mail_gateway.py --daemon`（生产：飞牛统一网关 unix socket `target/app.sock` + `var/app.sock`；并按设置 `API_ENABLED` 额外监听独立发信 API 端口，默认 `0.0.0.0:18765`，需 `X-API-Key` / `Authorization: Bearer`）；`--web`（本地预览 `127.0.0.1:18080`，不启动独立 API 端口，`api.preview=true`）。`main()` 里必须先 `sys.modules.setdefault("mail_gateway", sys.modules[__name__])`，否则 web 层拿到的 `GatewayError` 是另一个类，业务错误会变成 500。
- 数据目录：`MAIL_GATEWAY_DATA_DIR` 或 `TRIM_PKGVAR`（`/var/apps/mail-gateway/var`）。文件：`accounts.json`（SMTP 授权码原文，0600）、`api-keys.json`（只存 sha256）、`stats.json`、`history.jsonl`（轮转：最多 5000 行 / 4 MB）、`mail-gateway.env`、`logs/mail-gateway.log`。全部原子写 + 0600。
- 管理界面 `vendor/app/ui/`（`index.html` / `app.css` / `app.js` / `favicon.svg`，原生 HTML/CSS/JS，无外链、CSP 禁内联脚本与内联样式）。改前端遵循 `apple-design` skill，并运行 `node C:\Users\szjm\.agents\skills\apple-design\scripts\contrast.mjs vendor/app/ui/app.css --tokens references/tokens.md` 校验对比度。
- **飞牛网关前缀 / base href（v1.0.1 起，参考 epic-claimer-fpk v1.3.0）**：桌面弹窗打开的是无尾斜杠 `/app/mail-gateway`，服务端返回 HTML 时必须注入 `<base href="/<前缀>/">`（`mail_gateway_web.gateway_base_path()` 优先读 `MAIL_GATEWAY_BASE_PATH` / `WEB_BASE_PATH`，否则按请求 `raw_path` 前缀推断；`fpk/cmd/main` 启动行导出 `MAIL_GATEWAY_BASE_PATH="${GATEWAY_PREFIX}"`），CSP `base-uri 'self'`；静态资源 404 写 WARN 日志（`Web 静态资源 404`）；前端 `BASE` 由 `location.pathname` 推出，`openStandalone()`（按钮「独立页面打开」）用 `location.origin + BASE + hash`。预览验证网关行为：`MAIL_GATEWAY_BASE_PATH=/app/mail-gateway python vendor/app/mail_gateway.py --web ...`，再访问 `http://127.0.0.1:18080/app/mail-gateway`（无尾斜杠）确认样式与资源 200。
- 打包：`scripts/build-fpk.mjs` 必须把 `fpk/ui/`（含 `ui/config` 与 `ui/images/icon_*.png`）与 `fpk/config/` 放进 `app.tgz`（解压后 `target/ui/config`），fnOS 才会按 `desktop_uidir=ui` 显示「打开」按钮和桌面图标。`cmd/` `wizard/` 放外层包根目录。安装/升级脚本自动生成命令行入口 `/usr/local/bin/mail-gateway`（`start|stop|restart|status` 走 `cmd/main`，其它参数透传 `mail_gateway.py`）。

## 常用命令
- 单测：`python -W ignore -m unittest discover -s tests`（27 个用例：账号/密钥校验、加权 3:1、交替轮询、冷却切换、固定账号、统计/历史、HTTP 管理流程、独立 API 端口热启停、`--web` 脚本入口异常映射、网关前缀 base 注入 / 资源 200 / 404 WARN / 环境变量优先）。
- 本地预览：`python vendor/app/mail_gateway.py --web --data-dir <临时目录> --web-port 18080`（数据目录里没有 `accounts.json` 就是空状态；可用假账号体验界面）。
- 打包：`node scripts/build-fpk.mjs`（产物 `dist/mail-gateway_<version>_all.fpk` 与 `SHA256SUMS.txt`，`dist/` 不入库；Release 附件发布 fpk）。
- 图标：源图 `scripts/icon_source.png` 由 `scripts/icon_source.svg` 栅格化（Edge headless `--default-background-color=00000000`）；缩放 `FFMPEG=... python scripts/make_icons.py` 生成 `fpk/ICON.PNG`(64)、`fpk/ICON_256.PNG`(256)、`fpk/ui/images/icon_64.png`、`icon_256.png`。
- 改版本：同步 `fpk/manifest` 的 `version` 与 `changelog`、`vendor/app/mail_gateway.py` 的 `APP_VERSION`，再打包。

## 约定
- `fpk/cmd/*`、`fpk/wizard/*`、`vendor/app/**`（含 `ui/*`）、`scripts/*.mjs` 必须 LF；打包脚本会检查 CRLF 并拒绝打包。
- 不记录、不输出任何凭据：账号接口永远不回传 `password`（只回 `has_password`）；调用密钥只在创建时返回一次明文，列表只给前缀；日志里不打印授权码、不打印 API Key 明文；界面里的收件地址用 `maskAddr` 脱敏显示。
- 发信 API 兼容 `/api/v1/send`（JSON 与 `application/x-www-form-urlencoded`）。响应统一 `{ok, ...}`；错误 `{ok:false, code, error, message?, attempts?}`。
- 提交信息用 Conventional Commits（feat/fix/docs/refactor/style/chore/test）并中文简述；每个独立改动单独 commit；提交前先跑单测 `python -W ignore -m unittest discover -s tests` 与 `node --check vendor/app/ui/app.js`。
- 设计参考（未复制源码）见 README「设计参考与致谢」，新增参考必须同步更新 README。