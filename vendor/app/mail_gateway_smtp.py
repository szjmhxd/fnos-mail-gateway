#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SMTP 收信（邮箱式接入）：把邮件网关当成一个普通邮箱来用。

原生 BetterGI 等只支持 SMTP 发信的工具，把「SMTP 服务器」指向本服务（默认端口 2525），
用户名填会话标识（如 bettergi）、密码填该会话专属的 mgw_ 密钥；网关校验通过后解析邮件，
交给账号池发送（与 HTTP API 共用自动均衡、冷却、统计与发送历史，来源记为 smtp）。

协议要点（纯标准库 socketserver 实现，仅明文，不提供 STARTTLS / SSL）：
- 必须 AUTH 后才能 MAIL FROM，未认证一律 530，不会成为开放中继；
- EHLO 只通告 AUTH PLAIN LOGIN / SIZE / 8BITMIME，**不通告 STARTTLS**：
  BetterGI（MailKit）按端口选加密方式——465 强制 SSL、587 强制 STARTTLS、25 不加密、
  其它端口（推荐 2525）自动协商；服务器不通告 STARTTLS 时 MailKit 自动明文继续并认证。
- 发件人：MAIL FROM / From 头里的邮箱地址如果正好是某个已启用的发件账号，就按「指定邮箱」用该账号发；
  否则自动均衡。真正发出去时 From 始终被改写为所选用账号的邮箱（与 API 一致，避免被上游拒信）。
"""

from __future__ import annotations

import base64
import binascii
import email.policy
import email.utils
import re
import socket
import socketserver
import threading
import traceback
from email.parser import BytesParser

import mail_gateway as mg

SMTP_IN_HOSTNAME = "mail-gateway"
MAX_SMTP_MESSAGE_BYTES = 20 * 1024 * 1024
MAX_SMTP_LINE = 64 * 1024
SMTP_SESSION_TIMEOUT = 120
MAX_AUTH_FAILS = 5


def _one_line(text, limit: int = 300) -> str:
    return re.sub(r"[\r\n]+", " ", str(text or "")).strip()[:limit]


def _decode_b64(text: str) -> str:
    raw = base64.b64decode((text or "").strip().encode("ascii", "ignore"), validate=False)
    return raw.decode("utf-8", "replace")


def parse_incoming_message(raw: bytes) -> dict:
    """把客户端投递的原始 MIME 解析成网关 send() 需要的字段。"""
    msg = BytesParser(policy=email.policy.default).parsebytes(raw)
    subject = _one_line(str(msg.get("Subject") or ""), mg.MAX_SUBJECT_LEN)
    from_email, from_name = "", ""
    try:
        for name, addr in email.utils.getaddresses([str(msg.get("From") or "")]):
            if addr and "@" in addr:
                from_email = addr.strip()
                from_name = _one_line(name, 60)
                break
    except Exception:  # noqa: BLE001
        pass
    text_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = (part.get_content_type() or "application/octet-stream").strip().lower()
        if "/" not in ctype:
            ctype = "application/octet-stream"
        disp = (part.get_content_disposition() or "").lower()
        filename = part.get_filename()
        try:
            payload = part.get_payload(decode=True)
        except Exception:  # noqa: BLE001
            payload = None
        if not isinstance(payload, (bytes, bytearray)):
            payload = b""
        payload = bytes(payload)
        is_attachment = disp == "attachment" or bool(filename)
        if ctype == "text/plain" and not is_attachment:
            charset = part.get_content_charset() or "utf-8"
            text_parts.append(payload.decode(charset, "replace"))
        elif ctype == "text/html" and not is_attachment:
            charset = part.get_content_charset() or "utf-8"
            html_parts.append(payload.decode(charset, "replace"))
        else:
            if not payload:
                continue
            name = filename or ("attachment-%d" % (len(attachments) + 1))
            attachments.append({
                "filename": name,
                "content_base64": base64.b64encode(payload).decode("ascii"),
                "content_type": ctype,
            })
    return {
        "subject": subject,
        "from_email": from_email,
        "from_name": from_name,
        "text": "\n".join(text_parts),
        "html": "\n".join(html_parts),
        "attachments": attachments,
    }


def smtp_reply_for_error(exc: mg.GatewayError) -> str:
    """把 GatewayError 映射为 SMTP 应答（4xx 可重试 / 5xx 永久失败）。"""
    status = int(getattr(exc, "status", 500) or 500)
    if status in (400, 404, 413):
        code = "552 5.3.4" if status == 413 else "554 5.6.0"
    elif status == 429:
        code = "452 4.3.1"
    elif status == 401:
        code = "530 5.7.0"
    else:
        code = "451 4.3.0"
    return f"{code} {_one_line(exc.message or exc.code, 280)}"


class _SMTPHandler(socketserver.StreamRequestHandler):
    # 每个连接的状态
    authed: dict | None = None
    mail_from: str | None = None
    rcpts: list[str]
    auth_failures: int

    # ---- 基础读写 ----
    def _reply(self, line: str) -> None:
        self.wfile.write(line.encode("utf-8") + b"\r\n")
        self.wfile.flush()

    def _readline(self) -> str | None:
        try:
            line = self.rfile.readline(MAX_SMTP_LINE)
        except (socket.timeout, TimeoutError, OSError):
            return None
        if not line:
            return None
        return line.decode("utf-8", "replace").strip("\r\n")

    # ---- 主循环 ----
    def handle(self) -> None:
        self.authed = None
        self.mail_from = None
        self.rcpts = []
        self.auth_failures = 0
        try:
            self.connection.settimeout(SMTP_SESSION_TIMEOUT)
        except OSError:
            pass
        self._reply(f"220 {SMTP_IN_HOSTNAME} ESMTP ready")
        try:
            while True:
                try:
                    raw = self.rfile.readline(MAX_SMTP_LINE)
                except (socket.timeout, TimeoutError):
                    try:
                        self._reply("421 4.4.2 Idle timeout, closing connection")
                    except OSError:
                        pass
                    break
                except OSError:
                    break
                if not raw:
                    break
                if len(raw) >= MAX_SMTP_LINE and not raw.endswith(b"\n"):
                    self._reply("500 5.5.2 Command line too long")
                    break
                text = raw.decode("utf-8", "replace").strip("\r\n")
                if not text:
                    self._reply("500 5.5.2 Empty command")
                    continue
                verb, _, arg = text.partition(" ")
                verb = verb.upper()
                arg = arg.strip()
                out = self._dispatch(verb, arg)
                if out is None:
                    break
                if out:
                    self._reply(out)
        except (ConnectionError, OSError):
            pass
        except Exception:  # noqa: BLE001
            self.server.log(f"SMTP 会话异常 {self.client_address[0]}：{traceback.format_exc()[-400:]}", "WARN")
        finally:
            try:
                self.wfile.flush()
            except Exception:  # noqa: BLE001
                pass

    def _dispatch(self, verb: str, arg: str) -> str | None:
        if verb == "EHLO":
            self._reset_transaction()
            return "\r\n".join([
                f"250-{SMTP_IN_HOSTNAME}",
                "250-AUTH PLAIN LOGIN",
                f"250-SIZE {MAX_SMTP_MESSAGE_BYTES}",
                "250-8BITMIME",
                "250 HELP",
            ])
        if verb == "HELO":
            self._reset_transaction()
            return f"250 {SMTP_IN_HOSTNAME}"
        if verb == "AUTH":
            return self._cmd_auth(arg)
        if verb == "MAIL":
            return self._cmd_mail(arg)
        if verb == "RCPT":
            return self._cmd_rcpt(arg)
        if verb == "DATA":
            return self._cmd_data()
        if verb == "RSET":
            self._reset_transaction()
            return "250 2.0.0 Ok"
        if verb == "NOOP":
            return "250 2.0.0 Ok"
        if verb == "QUIT":
            self._reply(f"221 2.0.0 {SMTP_IN_HOSTNAME} closing connection")
            return None
        if verb == "HELP":
            return "214 2.0.0 Commands: EHLO HELO AUTH MAIL RCPT DATA RSET NOOP QUIT"
        if verb == "STARTTLS":
            return "502 5.5.1 STARTTLS not supported (use port 2525 plaintext inside LAN/Tailscale)"
        return "500 5.5.1 Command not recognized"

    def _reset_transaction(self) -> None:
        self.mail_from = None
        self.rcpts = []

    # ---- AUTH ----
    def _cmd_auth(self, arg: str) -> str | None:
        if self.authed is not None:
            return "503 5.5.1 Already authenticated"
        parts = arg.split(None, 1)
        mech = parts[0].upper() if parts else ""
        initial = parts[1].strip() if len(parts) > 1 else ""
        if mech == "PLAIN":
            if initial:
                b64 = initial
            else:
                self._reply("334 ")
                line = self._readline()
                if line is None:
                    return None
                b64 = line.strip()
            try:
                raw = base64.b64decode(b64.encode("ascii", "ignore"), validate=False)
            except (binascii.Error, ValueError):
                return "535 5.7.8 Authentication credentials invalid"
            fields = raw.split(b"\x00")
            if len(fields) == 3:
                user, passwd = fields[1].decode("utf-8", "replace"), fields[2].decode("utf-8", "replace")
            elif len(fields) == 2:
                user, passwd = fields[0].decode("utf-8", "replace"), fields[1].decode("utf-8", "replace")
            else:
                return "535 5.7.8 Authentication credentials invalid"
        elif mech == "LOGIN":
            if initial:
                user_b64 = initial
            else:
                self._reply("334 VXNlcm5hbWU6")
                line = self._readline()
                if line is None:
                    return None
                user_b64 = line.strip()
            self._reply("334 UGFzc3dvcmQ6")
            line = self._readline()
            if line is None:
                return None
            pass_b64 = line.strip()
            try:
                user = _decode_b64(user_b64)
                passwd = _decode_b64(pass_b64)
            except (binascii.Error, ValueError):
                return "535 5.7.8 Authentication credentials invalid"
        else:
            return "504 5.5.4 Unrecognized authentication type"
        return self._try_auth(user, passwd)

    def _try_auth(self, user: str, passwd: str) -> str | None:
        info = None
        try:
            info = self.server.gw.authenticate_smtp(user, passwd)
        except Exception as exc:  # noqa: BLE001
            self.server.log(f"SMTP 认证异常 client={self.client_address[0]}：{exc}", "WARN")
        if info is None:
            self.auth_failures += 1
            self.server.log(f"SMTP 认证失败 user={_one_line(user, 60)!r} client={self.client_address[0]}（第 {self.auth_failures} 次）", "WARN")
            if self.auth_failures >= MAX_AUTH_FAILS:
                self._reply("421 4.7.0 Too many authentication failures, closing connection")
                return None
            return "535 5.7.8 Authentication credentials invalid"
        self.authed = info
        sess = info["session"]
        self.server.log(f"SMTP 认证成功 user={_one_line(user, 60)} 会话={sess.get('name', '')} client={self.client_address[0]}")
        return "235 2.7.0 Authentication successful"

    # ---- 信封 ----
    def _cmd_mail(self, arg: str) -> str:
        if self.authed is None:
            return "530 5.7.0 Authentication required"
        m = re.match(r"^FROM:\s*<([^>]*)>(.*)$", arg, re.IGNORECASE) or re.match(r"^FROM:\s*(\S+)(.*)$", arg, re.IGNORECASE)
        if not m:
            return "501 5.5.4 Syntax: MAIL FROM:<address>"
        self.mail_from = m.group(1).strip()
        self.rcpts = []
        return "250 2.1.0 Ok"

    def _cmd_rcpt(self, arg: str) -> str:
        if self.authed is None:
            return "530 5.7.0 Authentication required"
        if self.mail_from is None:
            return "503 5.5.1 Need MAIL command first"
        m = re.match(r"^TO:\s*<([^>]*)>(.*)$", arg, re.IGNORECASE) or re.match(r"^TO:\s*(\S+)(.*)$", arg, re.IGNORECASE)
        if not m:
            return "501 5.5.4 Syntax: RCPT TO:<address>"
        addr = m.group(1).strip()
        if not mg.is_valid_email(addr):
            return "550 5.1.1 Invalid recipient address"
        if len(self.rcpts) >= mg.MAX_RECIPIENTS:
            return "452 4.5.3 Too many recipients"
        if addr.lower() not in {r.lower() for r in self.rcpts}:
            self.rcpts.append(addr)
        return "250 2.1.5 Ok"

    # ---- DATA ----
    def _read_data(self) -> tuple[bytes | None, str]:
        chunks: list[bytes] = []
        total = 0
        too_big = False
        while True:
            try:
                line = self.rfile.readline(MAX_SMTP_LINE)
            except (socket.timeout, TimeoutError, OSError):
                return None, "closed"
            if not line:
                return None, "closed"
            if line in (b".\r\n", b".\n"):
                break
            total += len(line)
            if total > MAX_SMTP_MESSAGE_BYTES:
                too_big = True
                chunks = []
                continue
            if too_big:
                continue
            if line.startswith(b".."):
                line = line[1:]
            chunks.append(line)
        if too_big:
            return None, "too_big"
        return b"".join(chunks), ""

    def _cmd_data(self) -> str | None:
        if self.authed is None:
            return "530 5.7.0 Authentication required"
        if self.mail_from is None or not self.rcpts:
            return "503 5.5.1 Need RCPT command first"
        self._reply("354 End data with <CR><LF>.<CR><LF>")
        raw, err = self._read_data()
        if raw is None:
            if err == "too_big":
                self._reset_transaction()
                return "552 5.3.4 Message size exceeds fixed maximum message size"
            return None
        rcpts = list(self.rcpts)
        self._reset_transaction()
        try:
            return self._relay(raw, rcpts)
        except Exception:  # noqa: BLE001
            self.server.log(f"SMTP 投递异常 client={self.client_address[0]}：{traceback.format_exc()[-500:]}", "ERROR")
            return "451 4.3.0 Temporary relay failure"

    def _relay(self, raw: bytes, rcpts: list[str]) -> str:
        gw = self.server.gw
        info = self.authed or {}
        session = info.get("session") or {}
        key_rec = info.get("key") or {}
        try:
            parsed = parse_incoming_message(raw)
        except Exception as exc:  # noqa: BLE001
            gw.log(f"SMTP 邮件解析失败 会话={session.get('name', '')}：{exc}", "WARN")
            return "554 5.6.0 Unable to parse message"
        subject = parsed["subject"] or "（无主题）"
        text = parsed["text"]
        html = parsed["html"]
        if not text.strip():
            text = None
        if not html.strip():
            html = None
        if text is None and html is None:
            return "554 5.6.0 Message has no text or html body"
        params: dict = {
            "to": rcpts,
            "subject": subject,
            "attachments": parsed["attachments"],
        }
        if text is not None:
            params["text"] = text
        if html is not None:
            params["html"] = html
        if parsed["from_name"]:
            params["from_name"] = parsed["from_name"]
        # From / MAIL FROM 与某个已启用的发件账号邮箱一致 → 指定邮箱发送；否则自动均衡
        sender_addr = parsed["from_email"] or self.mail_from or ""
        acc = gw.account_by_email(sender_addr) if sender_addr else None
        if acc is not None:
            params["from"] = acc["id"]
        try:
            result = gw.send(params, api_key=key_rec, source="smtp")
        except mg.GatewayError as exc:
            gw.log(f"SMTP 投递失败 会话={session.get('name', '')} 收件人={','.join(rcpts)}：{exc.code} {exc.message}", "WARN")
            return smtp_reply_for_error(exc)
        gw.log(f"SMTP 投递成功 {result.get('id')} 会话={session.get('name', '')} 账号={result['account'].get('email')} 收件人={','.join(rcpts)} 模式={result.get('mode')}")
        return f"250 2.0.0 Ok: queued as {result.get('id', '')}"


class _SMTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, addr, gw, log):
        self.gw = gw
        self.log = log
        super().__init__(addr, _SMTPHandler)

    def handle_error(self, request, client_address):
        try:
            self.log(f"SMTP 连接异常 {client_address}：{traceback.format_exc()[-300:]}", "WARN")
        except Exception:  # noqa: BLE001
            pass


class SmtpListener:
    """SMTP 收信监听器：按设置动态启停 / 改地址与端口（与 ApiListener 同构）。"""

    def __init__(self, gw, log):
        self.gw = gw
        self.log = log
        self.srv = None
        self.thread = None
        self.lock = threading.Lock()

    def apply(self) -> None:
        with self.lock:
            self._stop_locked()
            enabled = self.gw.settings.bool("SMTP_ENABLED", True)
            bind = (self.gw.settings.get("SMTP_BIND", mg.DEFAULT_SMTP_IN_BIND) or mg.DEFAULT_SMTP_IN_BIND).strip()
            port = self.gw.settings.int("SMTP_PORT", mg.DEFAULT_SMTP_IN_PORT) or mg.DEFAULT_SMTP_IN_PORT
            if not enabled:
                self.gw.smtp_status = {"running": False, "enabled": False, "bind": bind, "port": port, "error": ""}
                self.log("SMTP 收信端口已关闭（HTTP 发信 API 不受影响）")
                return
            try:
                srv = _SMTPServer((bind, port), self.gw, self.log)
            except OSError as exc:
                error = f"无法监听 {bind}:{port}：{exc}"
                self.gw.smtp_status = {"running": False, "enabled": True, "bind": bind, "port": port, "error": error}
                self.log(f"SMTP 收信端口启动失败：{error}", "WARN")
                return
            actual_port = int(srv.server_address[1])
            thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.3},
                                      name="mail-gateway-smtp", daemon=True)
            thread.start()
            self.srv = srv
            self.thread = thread
            self.gw.smtp_status = {"running": True, "enabled": True, "bind": bind, "port": actual_port, "error": ""}
            self.log(f"SMTP 收信端口已监听 {bind}:{actual_port}（用户名=会话标识，密码=该会话专属 mgw_ 密钥，仅明文）")

    def _stop_locked(self) -> None:
        if self.srv is not None:
            try:
                self.srv.shutdown()
                self.srv.server_close()
            except Exception:  # noqa: BLE001
                pass
            self.srv = None
            self.thread = None

    def stop(self) -> None:
        with self.lock:
            self._stop_locked()