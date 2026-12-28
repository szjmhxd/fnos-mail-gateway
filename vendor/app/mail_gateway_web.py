#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""邮件网关 Web / API 服务层。

- 管理界面 + 管理接口（/api/...）：只通过飞牛统一网关的 Unix Socket 提供（不占 TCP 端口，登录态由飞牛统一校验）。
- 发信 API（/api/v1/...）：既可以走飞牛统一网关，也可以在「独立 API 端口」（默认 18765）上提供，
  独立端口必须携带 API Key（请求头 X-API-Key 或 Authorization: Bearer）。
- 仅本地预览（--web）时才额外监听 127.0.0.1 的 TCP 管理端口，用于开发调试。
"""

from __future__ import annotations

import json
import os
import re
import socket
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlparse

try:  # Windows 本地开发没有 UnixStreamServer（仅影响本地预览，fnOS 上可用）
    from socketserver import UnixStreamServer
except ImportError:  # pragma: no cover
    UnixStreamServer = None  # type: ignore

from mail_gateway import (
    AGENT_KEY_TTL_DEFAULT,
    AGENT_KEY_TTL_MAX,
    AGENT_KEY_TTL_MIN,
    APP_NAME,
    APP_VERSION,
    DEFAULT_API_BIND,
    DEFAULT_API_PORT,
    DEFAULT_SMTP_IN_BIND,
    DEFAULT_SMTP_IN_PORT,
    GatewayError,
    Logger,
    agent_scopes_payload,
    fmt_time,
)
from mail_gateway_smtp import SmtpListener

PREFIXES = ("/app/mail-gateway",)
MAX_BODY_BYTES = 16 * 1024 * 1024
STATIC_TYPES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; base-uri 'self'; form-action 'none'; frame-ancestors 'self'"
)
STATIC_ASSET_EXTS = (".js", ".css", ".svg", ".png", ".ico", ".map")


def web_dir() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")


def gateway_base_path(request_path: str = "") -> str:
    """统一网关子路径前缀（如 /app/mail-gateway）；本地预览 / 根路径返回 ""。

    优先使用启动脚本（cmd/main）导出的 MAIL_GATEWAY_BASE_PATH（与 xiaomi-camera-viewer 的
    CAM_BASE_PATH、epic-claimer 的 EPIC_BASE_PATH 同一做法：即使飞牛网关把前缀剥掉也能算对），
    其次根据请求原始路径是否带网关前缀推断。

    飞牛桌面弹窗打开的是无尾斜杠地址 /app/mail-gateway，浏览器会把 index.html 里的相对路径
    app.css / app.js / favicon.svg 解析成 /app/app.css → 404（页面无样式、按钮无响应），
    所以返回 HTML 时会按这个前缀注入 <base href="<前缀>/">（见 _serve_static）。
    """
    env = (os.environ.get("MAIL_GATEWAY_BASE_PATH") or os.environ.get("WEB_BASE_PATH") or "").strip()
    if env.startswith("/") and env.strip("/"):
        return "/" + env.strip("/")
    for prefix in PREFIXES:
        if request_path == prefix or request_path.startswith(prefix + "/"):
            return prefix
    return ""


class _TCPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


if UnixStreamServer is not None:
    class _UnixServer(ThreadingMixIn, UnixStreamServer):
        daemon_threads = True
        allow_reuse_address = True

        def handle_error(self, request, client_address):
            pass
else:  # pragma: no cover
    _UnixServer = None  # type: ignore


def _extract_api_key(handler) -> str:
    key = handler.headers.get("X-API-Key") or handler.headers.get("X-Api-Key") or ""
    if not key:
        auth = handler.headers.get("Authorization") or ""
        if auth.lower().startswith("bearer "):
            key = auth[7:]
    return key.strip()


def _test_mail_defaults(subject: str = "", text: str = "") -> tuple[str, str]:
    now = fmt_time(int(__import__("time").time()))
    if not subject:
        subject = "邮件网关测试邮件"
    if not text:
        text = (
            "这是一封来自飞牛「邮件网关」的测试邮件。\n\n"
            f"发送时间：{now}\n"
            "如果你收到这封邮件，说明该邮箱授权码和 SMTP 配置可以正常发信。\n"
        )
    return subject, text


def make_handler(gw, log, admin: bool):
    """admin=True：飞牛统一网关（或本地预览）使用，可访问管理接口，/api/v1 免 Key。
    admin=False：独立发信 API 端口使用，只开放 /api/health 与 /api/v1/*，且必须带 API Key。
    """

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"MailGateway/{APP_VERSION}"

        def address_string(self):
            try:
                addr = self.client_address[0] if self.client_address else ""
                return addr or "unix"
            except Exception:  # noqa: BLE001
                return "unix"

        def log_message(self, fmt, *args):  # 静默访问日志，需要时看应用日志
            pass

        # ---- 响应工具 ----
        def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None, head_only=False):
            if isinstance(body, str):
                data = body.encode("utf-8")
            elif isinstance(body, (dict, list)):
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            else:
                data = body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if not head_only:
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def _json(self, code, payload):
            self._send(code, payload, "application/json; charset=utf-8")

        def _read_body(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0:
                return {}
            if length > MAX_BODY_BYTES:
                raise GatewayError(413, "payload_too_large", "请求体过大（上限 16 MB，附件总大小上限 10 MB）")
            raw = self.rfile.read(length).decode("utf-8", "replace")
            if not raw.strip():
                return {}
            ctype = (self.headers.get("Content-Type") or "").lower()
            if "application/x-www-form-urlencoded" in ctype:
                parsed = parse_qs(raw, keep_blank_values=True)
                return {k: (v[0] if len(v) == 1 else v) for k, v in parsed.items()}
            try:
                data = json.loads(raw)
            except ValueError:
                raise GatewayError(400, "bad_request", "请求体不是有效的 JSON")
            if not isinstance(data, dict):
                raise GatewayError(400, "bad_request", "请求体应为 JSON 对象")
            return data

        def _require_key(self):
            plain = _extract_api_key(self)
            rec = gw.verify_key(plain)
            if rec is None:
                if not plain:
                    raise GatewayError(401, "unauthorized", "缺少 API Key：请在请求头带上 X-API-Key（或在管理界面「会话」页复制专属调用密钥）")
                raise GatewayError(401, "unauthorized", "API Key 无效或已删除")
            return rec

        def _agent_auth(self, scope=None):
            """校验临时高权限 Key（mgk_…），并检查权限范围；每次调用都会记一次请求与最近使用时间。"""
            rec = gw.authenticate_agent_key(_extract_api_key(self), touch=True, client=self.address_string())
            if scope:
                gw.require_agent_scope(rec, scope)
            return rec

        def _api_v1_principal(self, scope, required=True):
            """发信 / 只读 v1 接口的调用方：mgw_ 调用密钥，或带对应权限的 mgk_ 临时高权限 Key。"""
            plain = _extract_api_key(self)
            if plain.strip().startswith("mgk_"):
                rec = self._agent_auth(scope)
                return {"kind": "agent", "id": rec["id"], "name": rec.get("name", "")}
            rec = gw.verify_key(plain)
            if rec is None and required:
                if not plain.strip():
                    raise GatewayError(401, "unauthorized", "缺少 API Key：请在请求头带上 X-API-Key（或在管理界面「会话」页复制专属调用密钥）")
                raise GatewayError(401, "unauthorized", "API Key 无效或已删除")
            return rec

        def _require_v1_key(self, scope):
            """独立 API 端口的只读 v1 接口：mgw_ 调用密钥直接放行，mgk_ 临时 Key 需要对应权限。"""
            plain = _extract_api_key(self)
            if plain.strip().startswith("mgk_"):
                self._agent_auth(scope)
                return
            self._require_key()

        def _serve_static(self, filename, ctype, head_only=False, raw_path=""):
            full = os.path.join(web_dir(), filename)
            try:
                with open(full, "rb") as fh:
                    data = fh.read()
            except OSError:
                return self._json(500, {"ok": False, "code": "static_missing", "error": "静态资源缺失，请重新安装应用"})
            extra = {}
            if filename.endswith(".html"):
                # 飞牛统一网关把应用挂在 /app/mail-gateway 下且地址没有尾斜杠：
                # 注入 <base href="<前缀>/"> 后，index.html 里的相对路径 app.css / app.js / favicon.svg
                # 才会指向前缀根，否则浏览器会去请求 /app/app.css → 404，页面无样式、按钮无响应。
                base = gateway_base_path(raw_path)
                html = data.decode("utf-8", "replace")
                if "<head>" in html:
                    html = html.replace("<head>", f'<head>\n<base href="{base}/">', 1)
                    data = html.encode("utf-8")
                extra["Content-Security-Policy"] = CSP
                extra["Cache-Control"] = "no-store"
            return self._send(200, data, ctype, extra=extra, head_only=head_only)

        # ---- 路由 ----
        def _route(self, method, head_only=False):
            parsed = urlparse(self.path)
            raw_path = parsed.path
            path = raw_path
            for prefix in PREFIXES:
                if path == prefix:
                    path = "/"
                    break
                if path.startswith(prefix + "/"):
                    path = path[len(prefix):]
                    break
            qs = parse_qs(parsed.query)
            try:
                if method == "GET":
                    return self._route_get(path, qs, head_only, raw_path)
                if method in ("POST", "PUT"):
                    return self._route_post(path, method)
                if method == "DELETE":
                    return self._route_delete(path)
                return self._json(405, {"ok": False, "code": "method_not_allowed", "error": "method not allowed"})
            except GatewayError as exc:
                return self._json(exc.status, exc.to_dict())
            except ValueError as exc:
                return self._json(400, {"ok": False, "code": "bad_request", "error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                log(f"接口异常 {method} {path}: {exc}\n{traceback.format_exc()}", "ERROR")
                return self._json(500, {"ok": False, "code": "internal_error", "error": "服务器内部错误，请查看应用日志"})

        def _route_get(self, path, qs, head_only, raw_path=""):
            if path in STATIC_TYPES:
                return self._serve_static(*STATIC_TYPES[path], head_only=head_only, raw_path=raw_path)
            if path == "/api/health":
                return self._json(200, {"ok": True, "app": APP_NAME, "version": APP_VERSION})
            if path == "/api/v1/accounts":
                if not admin:
                    self._require_v1_key("accounts:read")
                return self._json(200, {"ok": True, "day": gw.stats_view()["day"], "accounts": gw.list_accounts()})
            if path == "/api/v1/stats":
                if not admin:
                    self._require_v1_key("logs:read")
                return self._json(200, self._stats_payload())

            # ---- 给 Agent 的临时高权限 API（两种入口都可用，必须带 mgk_ 临时 Key） ----
            if path.startswith("/api/agent/"):
                return self._route_agent("GET", path, qs)

            if not admin:
                return self._json(404, {"ok": False, "code": "not_found", "error": "not found"})

            if admin and path.lower().endswith(STATIC_ASSET_EXTS):
                # 静态资源没命中时记一笔：多半是网关前缀下相对路径没解析对，方便排查页面「无样式 / 白屏」
                log(f"Web 静态资源 404: raw={raw_path} path={path}", "WARN")

            if path == "/api/overview":
                return self._json(200, gw.overview())
            if path == "/api/agent-keys":
                return self._json(200, {
                    "ok": True,
                    "items": gw.list_agent_keys(),
                    "scopes": agent_scopes_payload(),
                    "default_ttl_minutes": AGENT_KEY_TTL_DEFAULT,
                    "min_ttl_minutes": AGENT_KEY_TTL_MIN,
                    "max_ttl_minutes": AGENT_KEY_TTL_MAX,
                })
            if path == "/api/accounts":
                return self._json(200, {"ok": True, "accounts": gw.list_accounts()})
            if path == "/api/keys":
                return self._json(200, {"ok": True, "keys": gw.list_keys()})
            if path == "/api/sessions":
                return self._json(200, {"ok": True, "sessions": gw.list_sessions()})
            if path == "/api/logs":
                limit = 100
                try:
                    limit = int((qs.get("limit") or ["100"])[0] or 100)
                except ValueError:
                    limit = 100
                account = (qs.get("account") or [""])[0]
                status = (qs.get("status") or [""])[0]
                session = (qs.get("session") or [""])[0]
                return self._json(200, {"ok": True, "logs": gw.list_history(limit=limit, account=account, status=status, session=session)})
            if path == "/api/settings":
                return self._json(200, {"ok": True, "settings": gw.settings_view(), "api": gw.api_status, "smtp": gw.smtp_status})
            return self._json(404, {"ok": False, "code": "not_found", "error": "not found"})

        def _stats_payload(self):
            data = gw.stats_view()
            data["ok"] = True
            return data

        def _route_post(self, path, method):
            body = self._read_body()

            # ---- 发信 API（两种入口都可用） ----
            if path == "/api/v1/send":
                # 经飞牛统一网关调用且没带 Key 时免 Key（登录态由飞牛校验）；
                # 带了 Key 则按 Key 统计：mgw_ 调用密钥，或带 send 权限的 mgk_ 临时高权限 Key
                api_key = self._api_v1_principal("send", required=not admin)
                result = gw.send(body, api_key=api_key, source="api")
                result["ok"] = True
                return self._json(200, result)

            # ---- 给 Agent 的临时高权限 API（两种入口都可用，必须带 mgk_ 临时 Key） ----
            if path.startswith("/api/agent/"):
                return self._route_agent("POST", path, {}, body)

            if not admin:
                return self._json(404, {"ok": False, "code": "not_found", "error": "not found"})

            # ---- 管理接口 ----
            if path == "/api/agent-keys" and method == "POST":
                item = gw.create_agent_key(body)
                return self._json(200, {"ok": True, "item": item})

            m = re.match(r"^/api/agent-keys/([A-Za-z0-9_\-]+)/revoke$", path)
            if m and method == "POST":
                return self._json(200, gw.revoke_agent_key(m.group(1)))

            # ---- 会话（接入方，每个会话一个专属 mgw_ 发信密钥） ----
            if path == "/api/sessions" and method == "POST":
                return self._json(200, {"ok": True, "item": gw.create_session(body)})

            m = re.match(r"^/api/sessions/([A-Za-z0-9_\-]+)/rotate$", path)
            if m and method == "POST":
                return self._json(200, {"ok": True, "item": gw.rotate_session_key(m.group(1))})

            m = re.match(r"^/api/sessions/([A-Za-z0-9_\-]+)/toggle$", path)
            if m and method == "POST":
                return self._json(200, {"ok": True, "item": gw.update_session(m.group(1), {"enabled": body.get("enabled")})})

            m = re.match(r"^/api/sessions/([A-Za-z0-9_\-]+)$", path)
            if m and method in ("POST", "PUT"):
                return self._json(200, {"ok": True, "item": gw.update_session(m.group(1), body)})

            if path == "/api/accounts" and method == "POST":
                item = gw.add_account(body)
                return self._json(200, {"ok": True, "item": item})

            m = re.match(r"^/api/accounts/([A-Za-z0-9_\-]+)$", path)
            if m and method in ("POST", "PUT"):
                item = gw.update_account(m.group(1), body)
                return self._json(200, {"ok": True, "item": item})

            m = re.match(r"^/api/accounts/([A-Za-z0-9_\-]+)/test$", path)
            if m:
                return self._json(200, self._account_test(m.group(1), body))

            if path == "/api/keys" and method == "POST":
                item = gw.create_key(body)
                return self._json(200, {"ok": True, "item": item})

            m = re.match(r"^/api/keys/([A-Za-z0-9_\-]+)/toggle$", path)
            if m:
                res = gw.toggle_key(m.group(1), body.get("enabled"))
                return self._json(200, res)

            if path == "/api/settings" and method == "POST":
                saved = gw.save_settings(body)
                res = {"ok": True, "settings": saved, "api": gw.api_status, "smtp": gw.smtp_status}
                if saved.get("api_enabled"):
                    res["api"] = gw.api_status
                return self._json(200, res)

            if path == "/api/actions/send":
                result = gw.send(body, api_key=None, source="ui")
                result["ok"] = True
                return self._json(200, result)

            return self._json(404, {"ok": False, "code": "not_found", "error": "not found"})

        def _account_test(self, account_id, body):
            acc = None
            for item in gw.list_accounts():
                if item["id"] == account_id:
                    acc = item
                    break
            if acc is None:
                raise GatewayError(404, "account_not_found", "账号不存在")
            to = (body or {}).get("to") or ""
            if not str(to).strip():
                raise GatewayError(400, "bad_request", "请填写测试收件邮箱")
            subject, text = _test_mail_defaults(str((body or {}).get("subject") or ""), str((body or {}).get("text") or ""))
            params = {
                "to": to,
                "subject": subject,
                "text": text,
                "account": account_id,
            }
            result = gw.send(params, api_key=None, source="test")
            result["ok"] = True
            return result

        # ---- 给 Agent 的临时高权限 API（/api/agent/*，用 mgk_ 临时 Key 鉴权） ----
        def _route_agent(self, method, path, qs, body=None):
            body = body if isinstance(body, dict) else {}
            sub = path[len("/api/agent/"):].strip("/")

            if sub == "me" and method == "GET":
                rec = self._agent_auth(None)
                return self._json(200, {
                    "ok": True,
                    "key": gw.public_agent_key(rec),
                    "server": {"app": APP_NAME, "version": APP_VERSION, "time": fmt_time(int(__import__("time").time()))},
                    "scopes": agent_scopes_payload(),
                })

            if sub == "send" and method == "POST":
                rec = self._agent_auth("send")
                principal = {"kind": "agent", "id": rec["id"], "name": rec.get("name", "")}
                result = gw.send(body, api_key=principal, source="agent")
                result["ok"] = True
                return self._json(200, result)

            if sub == "accounts":
                if method == "GET":
                    self._agent_auth("accounts:read")
                    return self._json(200, {"ok": True, "day": gw.stats_view()["day"], "accounts": gw.list_accounts()})
                if method == "POST":
                    self._agent_auth("accounts:write")
                    item = gw.add_account(body)
                    return self._json(200, {"ok": True, "item": item})

            m = re.match(r"^accounts/([A-Za-z0-9_\-]+)/test$", sub)
            if m and method == "POST":
                self._agent_auth("accounts:write")
                return self._json(200, self._account_test(m.group(1), body))

            m = re.match(r"^accounts/([A-Za-z0-9_\-]+)$", sub)
            if m:
                if method in ("POST", "PUT"):
                    self._agent_auth("accounts:write")
                    item = gw.update_account(m.group(1), body)
                    return self._json(200, {"ok": True, "item": item})
                if method == "DELETE":
                    self._agent_auth("accounts:write")
                    return self._json(200, gw.delete_account(m.group(1)))

            # 会话：每个会话一个专属 mgw_ 发信密钥，统计与记录按会话归属
            if sub == "sessions":
                if method == "GET":
                    self._agent_auth("sessions:read")
                    return self._json(200, {"ok": True, "sessions": gw.list_sessions()})
                if method == "POST":
                    self._agent_auth("sessions:write")
                    return self._json(200, {"ok": True, "item": gw.create_session(body)})

            m = re.match(r"^sessions/([A-Za-z0-9_\-]+)/rotate$", sub)
            if m and method == "POST":
                self._agent_auth("sessions:write")
                return self._json(200, {"ok": True, "item": gw.rotate_session_key(m.group(1))})

            m = re.match(r"^sessions/([A-Za-z0-9_\-]+)/toggle$", sub)
            if m and method == "POST":
                self._agent_auth("sessions:write")
                return self._json(200, {"ok": True, "item": gw.update_session(m.group(1), {"enabled": body.get("enabled")})})

            m = re.match(r"^sessions/([A-Za-z0-9_\-]+)$", sub)
            if m:
                if method in ("POST", "PUT"):
                    self._agent_auth("sessions:write")
                    return self._json(200, {"ok": True, "item": gw.update_session(m.group(1), body)})
                if method == "DELETE":
                    self._agent_auth("sessions:write")
                    return self._json(200, gw.delete_session(m.group(1)))

            if sub == "keys":
                if method == "GET":
                    self._agent_auth("keys:read")
                    return self._json(200, {"ok": True, "keys": gw.list_keys()})
                if method == "POST":
                    self._agent_auth("keys:write")
                    item = gw.create_key(body)
                    return self._json(200, {"ok": True, "item": item})

            m = re.match(r"^keys/([A-Za-z0-9_\-]+)/toggle$", sub)
            if m and method == "POST":
                self._agent_auth("keys:write")
                return self._json(200, gw.toggle_key(m.group(1), body.get("enabled")))

            m = re.match(r"^keys/([A-Za-z0-9_\-]+)$", sub)
            if m and method == "DELETE":
                self._agent_auth("keys:write")
                return self._json(200, gw.delete_key(m.group(1)))

            if sub == "logs" and method == "GET":
                self._agent_auth("logs:read")
                limit = 100
                try:
                    limit = int((qs.get("limit") or ["100"])[0] or 100)
                except ValueError:
                    limit = 100
                account = (qs.get("account") or [""])[0]
                status = (qs.get("status") or [""])[0]
                session = (qs.get("session") or [""])[0]
                return self._json(200, {"ok": True, "logs": gw.list_history(limit=limit, account=account, status=status, session=session)})

            if sub == "stats" and method == "GET":
                self._agent_auth("logs:read")
                return self._json(200, self._stats_payload())

            if sub == "settings":
                if method == "GET":
                    self._agent_auth("settings:read")
                    return self._json(200, {"ok": True, "settings": gw.settings_view(), "api": gw.api_status, "smtp": gw.smtp_status})
                if method in ("POST", "PUT"):
                    self._agent_auth("settings:write")
                    saved = gw.save_settings(body)
                    return self._json(200, {"ok": True, "settings": saved, "api": gw.api_status, "smtp": gw.smtp_status})

            return self._json(404, {"ok": False, "code": "not_found", "error": "not found"})

        def _route_delete(self, path):
            if path.startswith("/api/agent/"):
                return self._route_agent("DELETE", path, {})
            if not admin:
                return self._json(404, {"ok": False, "code": "not_found", "error": "not found"})
            m = re.match(r"^/api/accounts/([A-Za-z0-9_\-]+)$", path)
            if m:
                return self._json(200, gw.delete_account(m.group(1)))
            m = re.match(r"^/api/keys/([A-Za-z0-9_\-]+)$", path)
            if m:
                return self._json(200, gw.delete_key(m.group(1)))
            m = re.match(r"^/api/sessions/([A-Za-z0-9_\-]+)$", path)
            if m:
                return self._json(200, gw.delete_session(m.group(1)))
            return self._json(404, {"ok": False, "code": "not_found", "error": "not found"})

        def do_GET(self):
            self._route("GET")

        def do_HEAD(self):
            self._route("GET", head_only=True)

        def do_POST(self):
            self._route("POST")

        def do_PUT(self):
            self._route("POST")

        def do_DELETE(self):
            self._route("DELETE")

    return Handler


def socket_paths(gw) -> list[str]:
    """fnOS 桌面网关会查找应用目录（TRIM_APPDEST）与数据目录（TRIM_PKGVAR）下的 app.sock。"""
    paths: list[str] = []
    for env_key in ("TRIM_APPDEST", "TRIM_PKGVAR"):
        base = (os.environ.get(env_key) or "").strip()
        if base:
            p = os.path.join(base, "app.sock")
            if p not in paths:
                paths.append(p)
    return paths


class ApiListener:
    """独立 TCP 发信 API 监听器：按设置动态启停/改端口。"""

    def __init__(self, gw, log):
        self.gw = gw
        self.log = log
        self.srv = None
        self.thread = None
        self.lock = threading.Lock()

    def apply(self):
        with self.lock:
            self._stop_locked()
            enabled = self.gw.settings.bool("API_ENABLED", True)
            bind = (self.gw.settings.get("API_BIND", DEFAULT_API_BIND) or DEFAULT_API_BIND).strip()
            try:
                port = int(self.gw.settings.get("API_PORT", str(DEFAULT_API_PORT)) or DEFAULT_API_PORT)
            except ValueError:
                port = DEFAULT_API_PORT
            if not enabled:
                self.gw.api_status = {"running": False, "enabled": False, "bind": bind, "port": port, "error": ""}
                self.log("独立发信 API 端口已关闭（管理界面仍可通过飞牛统一网关使用）")
                return
            handler = make_handler(self.gw, self.log, admin=False)
            try:
                srv = _TCPServer((bind, port), handler)
            except OSError as exc:
                error = f"无法监听 {bind}:{port}：{exc}"
                self.gw.api_status = {"running": False, "enabled": True, "bind": bind, "port": port, "error": error}
                self.log(f"发信 API 启动失败：{error}", "WARN")
                return
            thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.3},
                                      name="mail-gateway-api", daemon=True)
            thread.start()
            self.srv = srv
            self.thread = thread
            self.gw.api_status = {"running": True, "enabled": True, "bind": bind, "port": port, "error": ""}
            self.log(f"发信 API 已监听 http://{bind}:{port}/api/v1/send（需要 API Key）")

    def _stop_locked(self):
        if self.srv is not None:
            try:
                self.srv.shutdown()
                self.srv.server_close()
            except Exception:  # noqa: BLE001
                pass
            self.srv = None
            self.thread = None

    def stop(self):
        with self.lock:
            self._stop_locked()


class WebServers:
    def __init__(self):
        self.tcp = []
        self.unix = []  # [(server, path)]
        self.api_listener = None
        self.smtp_listener = None
        self._closed = False

    def shutdown_all(self):
        if self._closed:
            return
        self._closed = True
        for srv in self.tcp:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass
        for srv, path in self.unix:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass
            try:
                if os.path.exists(path):
                    os.unlink(path)
            except OSError:
                pass
        if self.api_listener is not None:
            try:
                self.api_listener.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.smtp_listener is not None:
            try:
                self.smtp_listener.stop()
            except Exception:  # noqa: BLE001
                pass


def start_servers(gw, log, host=None, port=None, bind_sockets=True, api_tcp=True, smtp_tcp=False, tcp=False):
    """启动服务：
    - bind_sockets=True：监听 TRIM_APPDEST / TRIM_PKGVAR 下的 app.sock（飞牛统一网关）。
    - api_tcp=True：按设置启动独立发信 API 端口（默认 18765，需要 API Key）。
    - smtp_tcp=True：按设置启动「邮箱式」SMTP 收信端口（默认 2525，AUTH 会话密钥；守护进程模式开启）。
    - tcp=True（仅 --web 本地调试）：在 host:port 上监听管理界面 + 接口（默认 127.0.0.1:18080）。
    """
    res = WebServers()

    if tcp:
        bind_host = (host or "127.0.0.1").strip()
        bind_port = port if port is not None else 18080
        srv = _TCPServer((bind_host, int(bind_port)), make_handler(gw, log, admin=True))
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.3}, name="mail-gateway-web", daemon=True).start()
        res.tcp.append(srv)
        actual_port = srv.server_address[1]
        log(f"本地预览管理界面：http://{bind_host}:{actual_port}/（仅本机调试用）")

    if api_tcp:
        listener = ApiListener(gw, log)
        res.api_listener = listener
        listener.apply()
        gw._api_listener = listener  # 设置保存后由 web 层调用 apply() 热生效
    else:
        # 本地预览（--web）不启动独立 API 端口：明确标记，避免界面误报「启动失败」
        gw.api_status = {
            "running": False,
            "enabled": False,
            "bind": (gw.settings.get("API_BIND", DEFAULT_API_BIND) or DEFAULT_API_BIND).strip(),
            "port": int(gw.settings.int("API_PORT", DEFAULT_API_PORT) or DEFAULT_API_PORT),
            "error": "",
            "preview": True,
        }

    if smtp_tcp:
        smtp_listener = SmtpListener(gw, log)
        res.smtp_listener = smtp_listener
        smtp_listener.apply()
    else:
        # 本地预览（--web）不启动 SMTP 收信端口：明确标记，避免界面误报「启动失败」
        gw.smtp_status = {
            "running": False,
            "enabled": False,
            "bind": (gw.settings.get("SMTP_BIND", DEFAULT_SMTP_IN_BIND) or DEFAULT_SMTP_IN_BIND).strip(),
            "port": int(gw.settings.int("SMTP_PORT", DEFAULT_SMTP_IN_PORT) or DEFAULT_SMTP_IN_PORT),
            "error": "",
            "preview": True,
        }

    if bind_sockets:
        if _UnixServer is None:
            log("当前平台不支持 unix socket，跳过飞牛统一网关监听", "WARN")
        else:
            handler = make_handler(gw, log, admin=True)
            for sp in socket_paths(gw):
                try:
                    os.makedirs(os.path.dirname(sp), exist_ok=True)
                    if os.path.exists(sp):
                        os.unlink(sp)
                    srv = _UnixServer(sp, handler)
                    try:
                        os.chmod(sp, 0o666)
                    except OSError:
                        pass
                    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.3},
                                     name="mail-gateway-web-unix", daemon=True).start()
                    res.unix.append((srv, sp))
                    log(f"管理界面已监听飞牛统一网关 unix socket {sp}（/app/mail-gateway）")
                except Exception as exc:  # noqa: BLE001
                    log(f"无法监听 unix socket {sp}: {exc}", "WARN")

    if not res.tcp:
        api_ok = res.api_listener is not None and gw.api_status.get("running") is True
        smtp_ok = res.smtp_listener is not None and gw.smtp_status.get("running") is True
        if not res.unix and not api_ok and not smtp_ok:
            raise RuntimeError("没有任何可用的监听地址（飞牛统一网关 unix socket 创建失败）")

    # 保存设置后，如果是 API 端口/开关变化，热重启独立 API 监听器
    original_save = gw.save_settings

    def _save_and_reload(payload):
        before = (gw.settings.bool("API_ENABLED", True), gw.settings.get("API_BIND", ""), gw.settings.get("API_PORT", ""))
        smtp_before = (gw.settings.bool("SMTP_ENABLED", True), gw.settings.get("SMTP_BIND", ""), gw.settings.get("SMTP_PORT", ""))
        saved = original_save(payload)
        after = (saved.get("api_enabled"), saved.get("api_bind"), str(saved.get("api_port")))
        if before != after and res.api_listener is not None:
            res.api_listener.apply()
        smtp_after = (saved.get("smtp_enabled"), saved.get("smtp_bind"), str(saved.get("smtp_port")))
        if smtp_before != smtp_after and res.smtp_listener is not None:
            res.smtp_listener.apply()
        return saved

    gw.save_settings = _save_and_reload  # type: ignore[assignment]

    return res


def main(argv=None):  # pragma: no cover - 调试入口
    import argparse
    import mail_gateway

    parser = argparse.ArgumentParser(prog="mail-gateway-web")
    parser.add_argument("--data-dir", default="")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    args = parser.parse_args(argv)
    data_dir = args.data_dir or mail_gateway.resolve_data_dir()
    os.makedirs(os.path.join(data_dir, "logs"), exist_ok=True)
    log = Logger(os.path.join(data_dir, "logs", "mail-gateway.log"), echo=True)
    gw = mail_gateway.Gateway(data_dir, log)
    servers = start_servers(gw, log, host=args.host, port=args.port, bind_sockets=False, api_tcp=False, tcp=True)
    print(f"Mail Gateway dev server on http://{args.host}:{args.port}/  (Ctrl+C 退出)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        servers.shutdown_all()


if __name__ == "__main__":  # pragma: no cover
    main()