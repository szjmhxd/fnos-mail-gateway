#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""邮件网关（mail-gateway）核心：多邮箱授权码池 + 发信 API + 统计。

纯 Python 标准库实现（smtplib / email / http.server / sqlite 均不需要），
不依赖任何第三方包，也不依赖 Docker。

主要概念：
- 账号（account）：一个公共邮箱的 SMTP 配置（发件地址、SMTP 服务器、授权码/密码、日额度）。
- 调用密钥（api key）：发给脚本/服务的凭据（形如 mgw_xxxx），发信 API 用它鉴权。
- 临时高权限 Key（agent key）：给 Agent 临时用的高权限凭据（形如 mgk_xxxx_xxxx），带有效期（1~1440 分钟）
  和权限范围（权限勾选），可调用 /api/agent/* 管理账号、调用密钥、日志与设置；完整明文只在生成时返回一次，
  库里只存 SHA-256 哈希，过期或被吊销后立即失效。
- 自动均衡：不指定发件账号时，在可用账号池里按「剩余额度加权」的平滑加权轮询挑选；
  未设置日额度的账号按已知额度账号的平均剩余参与；所有账号都未设置额度时退化为严格交替轮询。
- 失败切换：自动模式下某个账号发送失败会进入冷却并换下一个账号重试（最多 MAX_ATTEMPTS 个）。
- 统计：按账号记录请求/成功/失败/今日成功/最后错误，按调用密钥记录请求/成功/失败，另有发送历史。
"""

from __future__ import annotations

import argparse
import base64
import email.utils
import hashlib
import json
import os
import re
import secrets
import signal
import smtplib
import socket
import ssl
import sys
import threading
import time
import traceback
from datetime import datetime

APP_NAME = "mail-gateway"
APP_VERSION = "1.2.0"
DEFAULT_API_PORT = 18765
DEFAULT_API_BIND = "0.0.0.0"
DEFAULT_SMTP_IN_PORT = 2525
DEFAULT_SMTP_IN_BIND = "0.0.0.0"
DEFAULT_COOLDOWN_MINUTES = 5
DEFAULT_MAX_ATTEMPTS = 3
SMTP_TIMEOUT = 20
MAX_RECIPIENTS = 50
MAX_SUBJECT_LEN = 500
MAX_ATTACHMENT_TOTAL = 10 * 1024 * 1024
MAX_HISTORY_LINES = 5000
HISTORY_ROTATE_BYTES = 4 * 1024 * 1024

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?)+$")
SECURITY_MODES = ("ssl", "starttls", "plain")

SETTINGS_ORDER = [
    ("API_ENABLED", "1", "是否开放独立 TCP 发信 API 端口（1 开 / 0 关；关闭后仍可经飞牛统一网关使用管理界面）"),
    ("API_BIND", DEFAULT_API_BIND, "发信 API 监听地址（0.0.0.0 = 所有网卡；127.0.0.1 = 仅本机）"),
    ("API_PORT", str(DEFAULT_API_PORT), "发信 API 监听端口"),
    ("SMTP_ENABLED", "1", "是否开放「邮箱式」SMTP 收信端口（1 开 / 0 关）：供原生 BetterGI 等只支持 SMTP 发信的工具填写"),
    ("SMTP_BIND", DEFAULT_SMTP_IN_BIND, "SMTP 收信端口监听地址（0.0.0.0 = 所有网卡；127.0.0.1 = 仅本机）"),
    ("SMTP_PORT", str(DEFAULT_SMTP_IN_PORT), "SMTP 收信端口（勿用 25/465/587：BetterGI 会按这三个端口强制不加密/SSL/STARTTLS；推荐 2525，其它端口由客户端自动协商为明文）"),
    ("COOLDOWN_MINUTES", str(DEFAULT_COOLDOWN_MINUTES), "账号发送失败后的冷却时长（分钟），冷却期内自动模式不再选它"),
    ("MAX_ATTEMPTS", str(DEFAULT_MAX_ATTEMPTS), "自动模式下单次请求最多尝试几个账号（失败自动换下一个）"),
    ("PUBLIC_URL", "", "可选的对外访问地址（仅用于界面展示 curl 示例，例如 http://100.100.10.77:18765）"),
]
SETTINGS_DEFAULTS = {key: default for key, default, _ in SETTINGS_ORDER}

# 临时高权限 Agent Key：权限范围（顺序即界面展示顺序）
AGENT_SCOPES = [
    ("send", "发送邮件", "调用 /api/agent/send 或 /api/v1/send 发信（同样走自动均衡与失败切换）"),
    ("sessions:read", "查看会话", "查看会话列表、各自专属的 mgw_ 发信密钥与发送统计（含密钥明文，便于复制给接入方）"),
    ("sessions:write", "管理会话", "新建、修改、启停、删除会话，轮换会话的专属密钥（轮换后旧密钥立即失效）"),
    ("accounts:read", "查看发件账号", "查看邮箱账号列表、今日用量与状态（授权码不回传）"),
    ("accounts:write", "管理发件账号", "新增、修改、删除、停用邮箱账号，测试账号发信"),
    ("keys:read", "查看旧版调用密钥", "查看旧版 mgw_ 调用密钥列表与统计（不含明文；新接入请用会话密钥）"),
    ("keys:write", "管理旧版调用密钥", "创建、启停、删除旧版 mgw_ 调用密钥（明文只在创建时返回一次）"),
    ("logs:read", "查看发送记录", "查看发送历史（可按会话筛选）、失败原因、统计与今日用量"),
    ("settings:read", "查看网关设置", "查看 API 端口、SMTP 收信端口、失败冷却、重试次数、对外地址等设置"),
    ("settings:write", "修改网关设置", "修改 API 端口、SMTP 收信端口、失败冷却、重试次数、对外地址等设置（立即生效）"),
]
AGENT_SCOPE_IDS = [sid for sid, _name, _desc in AGENT_SCOPES]
AGENT_SCOPE_NAMES = {sid: name for sid, name, _desc in AGENT_SCOPES}
AGENT_KEY_TTL_DEFAULT = 60
AGENT_KEY_TTL_MIN = 1
AGENT_KEY_TTL_MAX = 1440
AGENT_KEY_RETENTION_DAYS = 30
AGENT_KEY_PREFIX = "mgk_"

# 会话（接入方）：每个会话一个专属 mgw_ 发信密钥，统计与发送记录按会话归属
SESSION_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
SESSION_ID_PREFIX = "c_"


def agent_scopes_payload() -> list[dict]:
    return [{"id": sid, "name": name, "description": desc} for sid, name, desc in AGENT_SCOPES]


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_ts() -> int:
    return int(time.time())


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def fmt_time(ts) -> str:
    try:
        ts = int(ts or 0)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def atomic_write_text(path: str, text: str, mode: int = 0o600) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def atomic_write_json(path: str, obj, mode: int = 0o600) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n", mode)


def read_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


class Logger:
    """极简日志：写文件 + 同时输出到 stdout（nohup 会重定向到日志文件）。"""

    def __init__(self, log_file: str = "", echo: bool = True):
        self.path = log_file
        self.echo = echo
        self._lock = threading.Lock()
        if log_file:
            os.makedirs(os.path.dirname(log_file) or ".", exist_ok=True)

    def __call__(self, msg: str, level: str = "INFO") -> None:
        line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [{level}] {msg}"
        with self._lock:
            if self.path:
                try:
                    with open(self.path, "a", encoding="utf-8") as fh:
                        fh.write(line + "\n")
                except OSError:
                    pass
            if self.echo:
                try:
                    print(line, flush=True)
                except OSError:
                    pass


def null_log(_msg: str, _level: str = "INFO") -> None:
    pass


class GatewayError(Exception):
    """带 HTTP 状态码与错误码的业务错误。"""

    def __init__(self, status: int, code: str, message: str, extra: dict | None = None):
        super().__init__(message)
        self.status = int(status)
        self.code = code
        self.message = message
        self.extra = extra or {}

    def to_dict(self) -> dict:
        data = {"ok": False, "code": self.code, "error": self.message, "message": self.message}
        data.update(self.extra)
        return data


def _exc_text(exc: Exception) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text[:300]


# ---------------------------------------------------------------------------
# 配置文件（mail-gateway.env）
# ---------------------------------------------------------------------------
class Settings:
    def __init__(self, data_dir: str):
        self.path = os.path.join(data_dir, "mail-gateway.env")
        self._values = dict(SETTINGS_DEFAULTS)
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                for raw in fh:
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, _, value = line.partition("=")
                    key = key.strip()
                    value = value.strip()
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                        value = value[1:-1]
                    if key:
                        self._values[key] = value
        except OSError:
            pass
        if not os.path.exists(self.path):
            self._write()

    def _write(self) -> None:
        lines = [
            "# 邮件网关（mail-gateway）配置文件",
            "# 可在管理界面「设置」里在线修改；手动编辑本文件后需在应用中心重启本应用。",
            "",
        ]
        for key, default, comment in SETTINGS_ORDER:
            lines.append(f"# {comment}")
            lines.append(f"{key}={self._values.get(key, default)}")
            lines.append("")
        atomic_write_text(self.path, "\n".join(lines).rstrip("\n") + "\n", 0o600)

    def get(self, key: str, default: str = "") -> str:
        value = self._values.get(key)
        if value is None:
            return default
        return str(value)

    def int(self, key: str, default: int = 0) -> int:
        try:
            return int(str(self.get(key, "")).strip())
        except (TypeError, ValueError):
            return default

    def bool(self, key: str, default: bool = False) -> bool:
        raw = str(self.get(key, "")).strip().lower()
        if raw in ("1", "true", "yes", "on"):
            return True
        if raw in ("0", "false", "no", "off"):
            return False
        return default

    def update(self, values: dict) -> None:
        for key, _default, _comment in SETTINGS_ORDER:
            if key in values:
                self._values[key] = values[key]
        self._write()


# ---------------------------------------------------------------------------
# 地址与参数校验
# ---------------------------------------------------------------------------
def _clean_addr(addr: str) -> str:
    return (addr or "").strip()


def is_valid_email(addr: str) -> bool:
    return bool(EMAIL_RE.match(_clean_addr(addr)))


def parse_addr_list(value, field: str, required: bool = False) -> list[str]:
    """把 str（逗号/分号分隔，支持 "Name <a@b>"）或 list 解析成去重后的地址列表。"""
    if value is None:
        items: list[str] = []
    elif isinstance(value, str):
        items = [part for part in re.split(r"[,;]", value) if part.strip()]
    elif isinstance(value, (list, tuple)):
        items = [str(v) for v in value if str(v).strip()]
    else:
        raise GatewayError(400, "bad_request", f"{field} 应为邮箱地址字符串或字符串数组")

    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        pairs = email.utils.getaddresses([item])
        for _name, addr in pairs:
            addr = _clean_addr(addr)
            if not addr:
                continue
            if not is_valid_email(addr):
                raise GatewayError(400, "bad_request", f"{field} 中的邮箱地址无效：{addr}")
            low = addr.lower()
            if low not in seen:
                seen.add(low)
                out.append(addr)
    if required and not out:
        raise GatewayError(400, "bad_request", f"缺少收件人 {field}")
    if len(out) > MAX_RECIPIENTS:
        raise GatewayError(400, "bad_request", f"{field} 最多 {MAX_RECIPIENTS} 个收件人")
    return out


def _as_int(value, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise GatewayError(400, "bad_request", f"{field} 应为整数")
    try:
        num = int(str(value).strip())
    except (TypeError, ValueError):
        raise GatewayError(400, "bad_request", f"{field} 应为整数")
    if num < minimum or num > maximum:
        raise GatewayError(400, "bad_request", f"{field} 取值范围 {minimum} ~ {maximum}")
    return num


def _as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raw = str(value).strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off", ""):
        return False
    return bool(value)


def _short_text(value, field: str, max_len: int = 120) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r", " ").replace("\n", " ").strip()
    if len(text) > max_len:
        raise GatewayError(400, "bad_request", f"{field} 最长 {max_len} 个字符")
    return text


# ---------------------------------------------------------------------------
# 网关主体
# ---------------------------------------------------------------------------
class Gateway:
    def __init__(self, data_dir: str, log=null_log):
        self.data_dir = data_dir
        self.log = log
        os.makedirs(data_dir, exist_ok=True)
        self.settings = Settings(data_dir)
        self.accounts_path = os.path.join(data_dir, "accounts.json")
        self.stats_path = os.path.join(data_dir, "stats.json")
        self.keys_path = os.path.join(data_dir, "api-keys.json")
        self.sessions_path = os.path.join(data_dir, "sessions.json")
        self.agent_keys_path = os.path.join(data_dir, "agent-keys.json")
        self.history_path = os.path.join(data_dir, "history.jsonl")
        self._lock = threading.RLock()
        self._accounts: list[dict] = self._load_accounts()
        self._stats: dict = self._load_stats()
        self._keys: list[dict] = self._load_keys()
        self._sessions: list[dict] = self._load_sessions()
        self._agent_keys: list[dict] = self._load_agent_keys()
        self._migrate_keys_to_sessions()
        self._rr: dict[str, int] = {}  # 平滑加权轮询的当前权重（内存态，重启清零即可）
        self.api_status = {"running": False, "enabled": self.settings.bool("API_ENABLED", True),
                           "bind": self.settings.get("API_BIND", DEFAULT_API_BIND) or DEFAULT_API_BIND,
                           "port": self.settings.int("API_PORT", DEFAULT_API_PORT) or DEFAULT_API_PORT,
                           "error": ""}
        self.smtp_status = {"running": False, "enabled": self.settings.bool("SMTP_ENABLED", True),
                            "bind": self.settings.get("SMTP_BIND", DEFAULT_SMTP_IN_BIND) or DEFAULT_SMTP_IN_BIND,
                            "port": self.settings.int("SMTP_PORT", DEFAULT_SMTP_IN_PORT) or DEFAULT_SMTP_IN_PORT,
                            "error": ""}
        self._roll_day()

    # ------------------------- 持久化 -------------------------
    def _load_accounts(self) -> list[dict]:
        data = read_json(self.accounts_path, {"accounts": []})
        items = data.get("accounts") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        out = []
        for item in items:
            if isinstance(item, dict) and item.get("id") and item.get("email"):
                out.append(item)
        return out

    def _load_stats(self) -> dict:
        data = read_json(self.stats_path, {})
        if not isinstance(data, dict):
            data = {}
        data.setdefault("day", "")
        data.setdefault("today_ok", 0)
        data.setdefault("today_failed", 0)
        totals = data.get("totals")
        if not isinstance(totals, dict):
            totals = data["totals"] = {}
        for key in ("requests", "ok", "failed"):
            totals[key] = int(totals.get(key, 0) or 0)
        for bucket in ("accounts", "keys"):
            if not isinstance(data.get(bucket), dict):
                data[bucket] = {}
        data["today_ok"] = int(data.get("today_ok", 0) or 0)
        data["today_failed"] = int(data.get("today_failed", 0) or 0)
        return data

    def _load_keys(self) -> list[dict]:
        data = read_json(self.keys_path, {"keys": []})
        items = data.get("keys") if isinstance(data, dict) else None
        return [k for k in (items or []) if isinstance(k, dict) and k.get("id") and k.get("hash")]

    def _save_accounts(self) -> None:
        atomic_write_json(self.accounts_path, {"accounts": self._accounts}, 0o600)

    def _save_stats(self) -> None:
        atomic_write_json(self.stats_path, self._stats, 0o600)

    def _save_keys(self) -> None:
        atomic_write_json(self.keys_path, {"keys": self._keys}, 0o600)

    def _load_agent_keys(self) -> list[dict]:
        data = read_json(self.agent_keys_path, {"keys": []})
        items = data.get("keys") if isinstance(data, dict) else None
        return [k for k in (items or []) if isinstance(k, dict) and k.get("id") and k.get("hash")]

    def _load_sessions(self) -> list[dict]:
        data = read_json(self.sessions_path, {"sessions": []})
        items = data.get("sessions") if isinstance(data, dict) else None
        out = []
        for s in (items or []):
            if isinstance(s, dict) and s.get("id") and s.get("name") and s.get("key_id"):
                out.append(s)
        return out

    def _save_sessions(self) -> None:
        atomic_write_json(self.sessions_path, {"sessions": self._sessions}, 0o600)

    @staticmethod
    def _slug_session_name(text: str, fallback: str = "session") -> str:
        """把旧密钥名称转成合法的会话标识（只保留字母、数字、中划线、下划线）。"""
        raw = str(text or "").strip()
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", raw.replace(" ", "-")).strip("-_")
        if not slug or not re.match(r"^[A-Za-z0-9]", slug):
            return fallback
        return slug[:40]

    def _migrate_keys_to_sessions(self) -> None:
        """v1.2.0 升级：把还没有归属会话的旧调用密钥自动迁成同名会话（密钥继续有效，不用改调用方）。"""
        with self._lock:
            bound = {s.get("key_id") for s in self._sessions}
            changed = False
            for rec in self._keys:
                if rec["id"] in bound:
                    continue
                # 旧密钥只存过哈希，明文无法恢复（key 留空）；在「会话」页轮换后即可查看复制
                self._sessions.append(self._build_session(rec, ""))
                changed = True
            if changed:
                self._save_sessions()

    def _build_session(self, key_rec: dict, plain: str, display_name: str = "") -> dict:
        """为调用密钥记录构造一条会话（自动生成唯一会话标识），调用方负责 append + 保存。"""
        base = self._slug_session_name(display_name or key_rec.get("name") or key_rec["id"])
        used = {s.get("name") for s in self._sessions}
        name = base
        seq = 2
        while name in used:
            suffix = f"-{seq}"
            name = base[: 40 - len(suffix)] + suffix
            seq += 1
        now = now_ts()
        return {
            "id": self._new_session_id(),
            "name": name,
            "display_name": _short_text(display_name or key_rec.get("name") or name, "会话名称", 60),
            "remark": "",
            "key_id": key_rec["id"],
            "key": plain,
            "enabled": bool(key_rec.get("enabled", True)),
            "created_at": int(key_rec.get("created_at", 0) or now),
            "updated_at": now,
        }

    def _new_session_id(self) -> str:
        existing = {s.get("id") for s in self._sessions}
        sid = SESSION_ID_PREFIX + secrets.token_hex(4)
        while sid in existing:
            sid = SESSION_ID_PREFIX + secrets.token_hex(4)
        return sid

    def _find_session(self, ref: str) -> dict | None:
        ref = str(ref or "").strip()
        if not ref:
            return None
        for s in self._sessions:
            if s.get("id") == ref or s.get("name") == ref:
                return s
        return None

    def _save_agent_keys(self) -> None:
        atomic_write_json(self.agent_keys_path, {"keys": self._agent_keys}, 0o600)

    def _astat(self, account_id: str) -> dict:
        table = self._stats["accounts"]
        st = table.get(account_id)
        if not isinstance(st, dict):
            st = table[account_id] = {}
        for key in ("today_ok", "today_fail", "requests", "ok", "failed", "last_used_at", "last_ok_at",
                    "last_error_at", "cooldown_until", "consecutive_fail"):
            st.setdefault(key, 0)
        st.setdefault("last_error", "")
        return st

    def _kstat(self, key_id: str) -> dict:
        table = self._stats["keys"]
        st = table.get(key_id)
        if not isinstance(st, dict):
            st = table[key_id] = {}
        for key in ("requests", "ok", "failed", "today_ok", "today_failed", "last_used_at"):
            st.setdefault(key, 0)
        return st

    def _roll_day(self) -> None:
        today = today_str()
        if self._stats.get("day") != today:
            self._stats["day"] = today
            for st in self._stats["accounts"].values():
                st["today_ok"] = 0
                st["today_fail"] = 0
            for st in self._stats["keys"].values():
                if isinstance(st, dict):
                    st["today_ok"] = 0
                    st["today_failed"] = 0
            self._stats["today_ok"] = 0
            self._stats["today_failed"] = 0
            self._save_stats()

    # ------------------------- 账号管理 -------------------------
    def _validate_account(self, payload: dict, existing: dict | None = None) -> dict:
        base = dict(existing or {})
        if "email" in payload or not base.get("email"):
            email_addr = _clean_addr(payload.get("email", base.get("email", "")))
            if not is_valid_email(email_addr):
                raise GatewayError(400, "bad_request", "发件邮箱地址格式不正确")
            base["email"] = email_addr
        if "name" in payload or not base.get("name"):
            name = _short_text(payload.get("name", base.get("name", "")) or base["email"].split("@")[0], "账号名称", 60)
            base["name"] = name or base["email"]
        if "smtp_host" in payload or not base.get("smtp_host"):
            host = _short_text(payload.get("smtp_host", base.get("smtp_host", "")), "SMTP 服务器", 120)
            if not host or any(ch.isspace() for ch in host):
                raise GatewayError(400, "bad_request", "请填写 SMTP 服务器地址（如 smtp.163.com）")
            base["smtp_host"] = host
        if "security" in payload or not base.get("security"):
            sec = str(payload.get("security", base.get("security", "ssl")) or "ssl").strip().lower()
            if sec not in SECURITY_MODES:
                raise GatewayError(400, "bad_request", "加密方式只能是 ssl / starttls / plain")
            base["security"] = sec
        if "smtp_port" in payload or not base.get("smtp_port"):
            default_port = {"ssl": 465, "starttls": 587, "plain": 25}.get(base.get("security", "ssl"), 465)
            raw_port = payload.get("smtp_port", base.get("smtp_port", default_port))
            if raw_port in (None, ""):
                raw_port = default_port
            base["smtp_port"] = _as_int(raw_port, "SMTP 端口", 1, 65535)
        if "username" in payload or not base.get("username"):
            username = _short_text(payload.get("username", base.get("username", "")) or base["email"], "SMTP 用户名", 120)
            base["username"] = username or base["email"]
        if "password" in payload:
            pwd = payload.get("password")
            pwd = "" if pwd is None else str(pwd).strip()
            if pwd:
                base["password"] = pwd
        base.setdefault("password", "")
        if "from_name" in payload or "from_name" not in base:
            base["from_name"] = _short_text(payload.get("from_name", base.get("from_name", "")), "发件人显示名", 60)
        if "daily_limit" in payload or "daily_limit" not in base:
            raw_limit = payload.get("daily_limit", base.get("daily_limit", 0))
            base["daily_limit"] = 0 if raw_limit in (None, "") else _as_int(raw_limit, "每日额度", 0, 1000000)
        if "enabled" in payload or "enabled" not in base:
            base["enabled"] = _as_bool(payload.get("enabled", base.get("enabled", True)), True)
        if "remark" in payload or "remark" not in base:
            base["remark"] = _short_text(payload.get("remark", base.get("remark", "")), "备注", 200)
        return base

    def add_account(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise GatewayError(400, "bad_request", "请求体应为 JSON 对象")
        with self._lock:
            acc = self._validate_account(payload)
            existing_ids = {a["id"] for a in self._accounts}
            aid = "a_" + secrets.token_hex(4)
            while aid in existing_ids:
                aid = "a_" + secrets.token_hex(4)
            acc["id"] = aid
            acc["created_at"] = now_ts()
            acc["updated_at"] = acc["created_at"]
            self._accounts.append(acc)
            self._save_accounts()
            self.log(f"新增发件账号 {acc['name']} <{acc['email']}> ({aid})，SMTP {acc['smtp_host']}:{acc['smtp_port']} {acc['security']}")
            return self.public_account(acc)

    def _find_account(self, account_id: str) -> dict:
        for acc in self._accounts:
            if acc["id"] == account_id:
                return acc
        raise GatewayError(404, "account_not_found", "账号不存在")

    def update_account(self, account_id: str, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise GatewayError(400, "bad_request", "请求体应为 JSON 对象")
        with self._lock:
            acc = self._find_account(account_id)
            updated = self._validate_account(payload, acc)
            keep_fields = ("id", "created_at")
            for key in keep_fields:
                updated[key] = acc[key]
            updated["updated_at"] = now_ts()
            # 认证信息或服务器变化时清掉失败冷却，方便改完立刻重试
            cred_changed = any(
                updated.get(k) != acc.get(k) for k in ("smtp_host", "smtp_port", "security", "username", "password")
            )
            if cred_changed:
                st = self._astat(account_id)
                st["cooldown_until"] = 0
                st["consecutive_fail"] = 0
                self._save_stats()
            idx = self._accounts.index(acc)
            self._accounts[idx] = updated
            self._save_accounts()
            self.log(f"更新发件账号 {updated['name']} <{updated['email']}> ({account_id})")
            return self.public_account(updated)

    def delete_account(self, account_id: str) -> dict:
        with self._lock:
            acc = self._find_account(account_id)
            self._accounts.remove(acc)
            self._stats["accounts"].pop(account_id, None)
            self._rr.pop(account_id, None)
            self._save_accounts()
            self._save_stats()
            self.log(f"删除发件账号 {acc['name']} <{acc['email']}> ({account_id})")
            return {"ok": True, "deleted": account_id}

    def public_account(self, acc: dict) -> dict:
        st = self._stats["accounts"].get(acc["id"], {})
        limit = int(acc.get("daily_limit") or 0)
        today_ok = int(st.get("today_ok", 0))
        now = now_ts()
        cooldown_until = int(st.get("cooldown_until", 0) or 0)
        in_cooldown = cooldown_until > now
        remaining = max(0, limit - today_ok) if limit > 0 else None
        if not acc.get("enabled", True):
            status = "disabled"
        elif in_cooldown:
            status = "cooldown"
        elif limit > 0 and today_ok >= limit:
            status = "quota_exhausted"
        else:
            status = "ready"
        return {
            "id": acc["id"],
            "name": acc.get("name", ""),
            "email": acc.get("email", ""),
            "smtp_host": acc.get("smtp_host", ""),
            "smtp_port": int(acc.get("smtp_port") or 0),
            "security": acc.get("security", "ssl"),
            "username": acc.get("username", ""),
            "from_name": acc.get("from_name", ""),
            "daily_limit": limit,
            "enabled": bool(acc.get("enabled", True)),
            "remark": acc.get("remark", ""),
            "created_at": int(acc.get("created_at", 0) or 0),
            "updated_at": int(acc.get("updated_at", 0) or 0),
            "has_password": bool(acc.get("password")),
            "status": status,
            "stats": {
                "today_ok": today_ok,
                "today_fail": int(st.get("today_fail", 0)),
                "remaining": remaining,
                "requests": int(st.get("requests", 0)),
                "ok": int(st.get("ok", 0)),
                "failed": int(st.get("failed", 0)),
                "last_used_at": int(st.get("last_used_at", 0)),
                "last_ok_at": int(st.get("last_ok_at", 0)),
                "last_error": st.get("last_error", ""),
                "last_error_at": int(st.get("last_error_at", 0)),
                "consecutive_fail": int(st.get("consecutive_fail", 0)),
                "cooldown_until": cooldown_until if in_cooldown else 0,
            },
        }

    def list_accounts(self) -> list[dict]:
        with self._lock:
            self._roll_day()
            return [self.public_account(a) for a in self._accounts]

    # ------------------------- 调用密钥 -------------------------
    def public_key(self, rec: dict) -> dict:
        st = self._stats["keys"].get(rec["id"], {})
        return {
            "id": rec["id"],
            "name": rec.get("name", ""),
            "prefix": rec.get("prefix", ""),
            "enabled": bool(rec.get("enabled", True)),
            "created_at": int(rec.get("created_at", 0) or 0),
            "last_used_at": int(st.get("last_used_at", 0) or 0),
            "requests": int(st.get("requests", 0)),
            "ok": int(st.get("ok", 0)),
            "failed": int(st.get("failed", 0)),
        }

    def list_keys(self) -> list[dict]:
        with self._lock:
            return [self.public_key(k) for k in self._keys]

    def _find_key(self, key_id: str) -> dict | None:
        for rec in self._keys:
            if rec.get("id") == key_id:
                return rec
        return None

    def _new_key_record(self, name: str) -> tuple[dict, str]:
        """生成一条调用密钥记录（只存哈希）与明文；调用方负责 append + 保存。"""
        plain = "mgw_" + secrets.token_hex(16)
        existing = {k["id"] for k in self._keys}
        kid = "k_" + secrets.token_hex(4)
        while kid in existing:
            kid = "k_" + secrets.token_hex(4)
        rec = {
            "id": kid,
            "name": name,
            "prefix": plain[:10] + "…",
            "hash": hashlib.sha256(plain.encode("utf-8")).hexdigest(),
            "enabled": True,
            "created_at": now_ts(),
        }
        return rec, plain

    def create_key(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            payload = {}
        with self._lock:
            name = _short_text(payload.get("name", ""), "密钥名称", 60) or "未命名密钥"
            rec, plain = self._new_key_record(name)
            self._keys.append(rec)
            session = self._build_session(rec, plain)
            self._sessions.append(session)
            self._save_keys()
            self._save_sessions()
            self.log(f"新建调用密钥「{name}」({rec['id']})，前缀 {rec['prefix']}，已归属会话「{session['display_name']}」({session['name']})")
            result = self.public_key(rec)
            result["key"] = plain  # 明文只在创建时返回一次
            return result

    def delete_key(self, key_id: str) -> dict:
        with self._lock:
            for rec in self._keys:
                if rec["id"] == key_id:
                    self._keys.remove(rec)
                    self._stats["keys"].pop(key_id, None)
                    self._sessions = [s for s in self._sessions if s.get("key_id") != key_id]
                    self._save_keys()
                    self._save_stats()
                    self._save_sessions()
                    self.log(f"删除调用密钥「{rec.get('name', '')}」({key_id}) 及其会话")
                    return {"ok": True, "deleted": key_id}
        raise GatewayError(404, "key_not_found", "密钥不存在")

    def toggle_key(self, key_id: str, enabled) -> dict:
        with self._lock:
            for rec in self._keys:
                if rec["id"] == key_id:
                    rec["enabled"] = _as_bool(enabled, True)
                    for sess in self._sessions:
                        if sess.get("key_id") == key_id:
                            sess["enabled"] = rec["enabled"]
                            sess["updated_at"] = now_ts()
                    self._save_keys()
                    self._save_sessions()
                    return {"ok": True, "item": self.public_key(rec)}
        raise GatewayError(404, "key_not_found", "密钥不存在")

    def verify_key(self, plain: str) -> dict | None:
        plain = (plain or "").strip()
        if not plain:
            return None
        digest = hashlib.sha256(plain.encode("utf-8")).hexdigest()
        with self._lock:
            for rec in self._keys:
                if rec.get("enabled", True) and hmac_compare(digest, rec.get("hash", "")):
                    return rec
        return None

    # ------------------------- SMTP 收信（邮箱式接入：用户名=会话标识，密码=会话密钥） -------------------------
    def authenticate_smtp(self, username: str, password: str) -> dict | None:
        """校验 SMTP 收信 AUTH：密码必须是某个启用会话的专属 mgw_ 密钥。

        - 用户名填会话标识（bettergi）、会话 ID（c_xxxxxxxx），或形如 bettergi@任意后缀 的邮箱地址
          （取 @ 前部分匹配会话标识）；用户名也可以直接填密钥本身（等价于只校验密码）。
        - 返回 {"key": 调用密钥记录, "session": 会话记录}；不匹配 / 已停用 / 已轮换一律返回 None。
        """
        user = (username or "").strip()
        secret = (password or "").strip()
        if not secret and not user:
            return None
        # 兼容：用户名位置直接填了密钥（或把密钥与用户名填反）——只要用户名以 mgw_ 开头就按密钥处理
        if user.startswith("mgw_") and not secret.startswith("mgw_"):
            user, secret = secret, user
        if not secret:
            return None
        key_rec = self.verify_key(secret)
        if key_rec is None:
            return None
        with self._lock:
            sess = next((s for s in self._sessions if s.get("key_id") == key_rec["id"]), None)
        if sess is None or not sess.get("enabled", True):
            return None
        if user:
            cand = user.split("@", 1)[0] if "@" in user else user
            allowed = {str(sess.get("name", "")).lower(), str(sess.get("id", "")).lower()}
            if cand.lower() not in allowed:
                return None
        return {"key": key_rec, "session": dict(sess)}

    def account_by_email(self, address: str) -> dict | None:
        """按邮箱地址查找已启用的发件账号（SMTP 收信时用于判断是否按「指定邮箱」发送）。"""
        low = (address or "").strip().lower()
        if not low or "@" not in low:
            return None
        with self._lock:
            for acc in self._accounts:
                if acc.get("enabled", True) and acc.get("email", "").lower() == low:
                    return dict(acc)
        return None

    # ------------------------- 会话（接入方，每个会话一个专属 mgw_ 密钥） -------------------------
    def public_session(self, rec: dict, now: int | None = None) -> dict:
        """对外展示的会话信息：含专属密钥明文（按需可复制），统计取自绑定的调用密钥记录。"""
        key_id = rec.get("key_id", "")
        key_rec = self._find_key(key_id)
        st = self._stats["keys"].get(key_id, {})
        plain = str(rec.get("key") or "")
        return {
            "id": rec["id"],
            "name": rec.get("name", ""),
            "display_name": rec.get("display_name") or rec.get("name", ""),
            "remark": rec.get("remark", ""),
            "enabled": bool(rec.get("enabled", True)),
            "key_id": key_id,
            "key_prefix": (key_rec or {}).get("prefix", ""),
            "key": plain,
            "key_available": bool(plain),
            "created_at": int(rec.get("created_at", 0) or 0),
            "updated_at": int(rec.get("updated_at", 0) or 0),
            "stats": {
                "requests": int(st.get("requests", 0) or 0),
                "ok": int(st.get("ok", 0) or 0),
                "failed": int(st.get("failed", 0) or 0),
                "today_ok": int(st.get("today_ok", 0) or 0),
                "today_failed": int(st.get("today_failed", 0) or 0),
                "last_used_at": int(st.get("last_used_at", 0) or 0),
            },
        }

    def list_sessions(self) -> list[dict]:
        with self._lock:
            self._roll_day()
            items = [self.public_session(s) for s in self._sessions]
        items.sort(key=lambda item: item.get("created_at", 0))
        return items

    def _validate_session_name(self, value, current_id: str = "") -> str:
        name = _short_text(value, "会话标识", 40).strip()
        if not SESSION_NAME_RE.match(name):
            raise GatewayError(400, "bad_request", "会话标识只能由字母、数字、中划线和下划线组成（1~40 个字符，字母或数字开头）")
        for s in self._sessions:
            if s.get("name") == name and s.get("id") != current_id:
                raise GatewayError(409, "session_exists", f"会话标识「{name}」已被占用，请换一个")
        return name

    def create_session(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            payload = {}
        with self._lock:
            name = self._validate_session_name(payload.get("name", ""))
            display_name = _short_text(payload.get("display_name", "") or name, "会话名称", 60) or name
            remark = _short_text(payload.get("remark", ""), "备注", 200)
            enabled = _as_bool(payload.get("enabled"), True)
            now = now_ts()
            rec, plain = self._new_key_record(name)
            rec["enabled"] = enabled
            self._keys.append(rec)
            session = {
                "id": self._new_session_id(),
                "name": name,
                "display_name": display_name,
                "remark": remark,
                "key_id": rec["id"],
                "key": plain,
                "enabled": enabled,
                "created_at": now,
                "updated_at": now,
            }
            self._sessions.append(session)
            self._save_keys()
            self._save_sessions()
            self.log(f"新建会话「{display_name}」({name} / {session['id']})，专属密钥前缀 {rec['prefix']}")
            return self.public_session(session, now)

    def update_session(self, session_id: str, payload: dict) -> dict:
        if not isinstance(payload, dict):
            payload = {}
        with self._lock:
            sess = self._find_session(session_id)
            if sess is None:
                raise GatewayError(404, "session_not_found", "会话不存在")
            key_rec = self._find_key(sess.get("key_id", ""))
            changes: list[str] = []
            if "name" in payload and str(payload.get("name") or "").strip() != sess.get("name"):
                new_name = self._validate_session_name(payload.get("name"), sess["id"])
                sess["name"] = new_name
                if key_rec is not None:
                    key_rec["name"] = new_name
                changes.append(f"标识→{new_name}")
            if "display_name" in payload:
                sess["display_name"] = _short_text(payload.get("display_name", ""), "会话名称", 60) or sess["name"]
                changes.append("名称")
            if "remark" in payload:
                sess["remark"] = _short_text(payload.get("remark", ""), "备注", 200)
                changes.append("备注")
            if "enabled" in payload:
                enabled = _as_bool(payload.get("enabled"), True)
                sess["enabled"] = enabled
                if key_rec is not None:
                    key_rec["enabled"] = enabled
                changes.append("启用" if enabled else "停用")
            if key_rec is not None and key_rec.get("name") != sess["name"]:
                key_rec["name"] = sess["name"]
            sess["updated_at"] = now_ts()
            self._save_keys()
            self._save_sessions()
            if changes:
                self.log(f"更新会话「{sess.get('display_name')}」({sess['id']})：{'、'.join(changes)}")
            return self.public_session(sess)

    def rotate_session_key(self, session_id: str) -> dict:
        """给会话换一个新的 mgw_ 密钥（记录 ID 不变，统计与历史继续累计），旧密钥立即失效。"""
        with self._lock:
            sess = self._find_session(session_id)
            if sess is None:
                raise GatewayError(404, "session_not_found", "会话不存在")
            key_rec = self._find_key(sess.get("key_id", ""))
            plain = "mgw_" + secrets.token_hex(16)
            if key_rec is None:
                key_rec, plain = self._new_key_record(sess["name"])
                self._keys.append(key_rec)
                sess["key_id"] = key_rec["id"]
            else:
                key_rec["hash"] = hashlib.sha256(plain.encode("utf-8")).hexdigest()
                key_rec["prefix"] = plain[:10] + "…"
                key_rec["name"] = sess["name"]
            key_rec["enabled"] = bool(sess.get("enabled", True))
            sess["key"] = plain
            sess["updated_at"] = now_ts()
            self._save_keys()
            self._save_sessions()
            self.log(f"轮换会话密钥「{sess.get('display_name')}」({session_id})，新前缀 {key_rec['prefix']}，旧密钥已失效")
            return self.public_session(sess)

    def delete_session(self, session_id: str) -> dict:
        with self._lock:
            sess = self._find_session(session_id)
            if sess is None:
                raise GatewayError(404, "session_not_found", "会话不存在")
            self._sessions.remove(sess)
            key_id = sess.get("key_id", "")
            if key_id:
                self._keys = [k for k in self._keys if k.get("id") != key_id]
                self._stats["keys"].pop(key_id, None)
                self._save_keys()
                self._save_stats()
            self._save_sessions()
            self.log(f"删除会话「{sess.get('display_name')}」({session_id})，同时删除其专属密钥")
            return {"ok": True, "deleted": session_id}

    # ------------------------- 临时高权限 Agent Key -------------------------
    def _find_agent_key(self, key_id: str) -> dict | None:
        for rec in self._agent_keys:
            if rec.get("id") == key_id:
                return rec
        return None

    @staticmethod
    def agent_key_status(rec: dict, now: int | None = None) -> str:
        now = now_ts() if now is None else now
        if int(rec.get("revoked_at", 0) or 0) > 0:
            return "revoked"
        if int(rec.get("expires_at", 0) or 0) <= now:
            return "expired"
        return "active"

    def public_agent_key(self, rec: dict, now: int | None = None) -> dict:
        """对外展示的临时 Key 信息（永不包含明文与哈希）。"""
        now = now_ts() if now is None else now
        status = self.agent_key_status(rec, now)
        expires_at = int(rec.get("expires_at", 0) or 0)
        scopes = set(rec.get("scopes") or [])
        return {
            "id": rec["id"],
            "name": rec.get("name", ""),
            "prefix": rec.get("prefix", ""),
            "scopes": [sid for sid in AGENT_SCOPE_IDS if sid in scopes],
            "status": status,
            "created_at": int(rec.get("created_at", 0) or 0),
            "expires_at": expires_at,
            "revoked_at": int(rec.get("revoked_at", 0) or 0),
            "last_used_at": int(rec.get("last_used_at", 0) or 0),
            "remaining_seconds": max(0, expires_at - now) if status == "active" else 0,
            "requests": int(rec.get("requests", 0) or 0),
            "ok": int(rec.get("ok", 0) or 0),
            "failed": int(rec.get("failed", 0) or 0),
        }

    def list_agent_keys(self) -> list[dict]:
        with self._lock:
            now = now_ts()
            items = [self.public_agent_key(rec, now) for rec in self._agent_keys]
        items.sort(key=lambda item: item.get("created_at", 0), reverse=True)
        return items

    def _prune_agent_keys(self, now: int) -> None:
        """清理过期/吊销超过保留期（默认 30 天）的临时 Key 记录（内存态，随下次保存落盘）。"""
        cutoff = now - AGENT_KEY_RETENTION_DAYS * 86400
        keep: list[dict] = []
        for rec in self._agent_keys:
            dead_at = int(rec.get("revoked_at", 0) or 0) or int(rec.get("expires_at", 0) or 0)
            if dead_at and dead_at < cutoff:
                continue
            keep.append(rec)
        if len(keep) != len(self._agent_keys):
            self._agent_keys[:] = keep

    def create_agent_key(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            payload = {}
        with self._lock:
            now = now_ts()
            name = _short_text(payload.get("name", ""), "用途 / 领取人", 80) or "未命名临时 Key"
            ttl = _as_int(payload.get("ttl_minutes", AGENT_KEY_TTL_DEFAULT), "有效期（分钟）",
                          AGENT_KEY_TTL_MIN, AGENT_KEY_TTL_MAX)
            raw_scopes = payload.get("scopes")
            if raw_scopes is None:
                raw_scopes = list(AGENT_SCOPE_IDS)
            elif isinstance(raw_scopes, str):
                raw_scopes = [part.strip() for part in raw_scopes.split(",") if part.strip()]
            if not isinstance(raw_scopes, list) or not raw_scopes:
                raise GatewayError(400, "bad_request", "请至少勾选一项权限范围")
            wanted: set[str] = set()
            for item in raw_scopes:
                sid = str(item).strip()
                if sid not in AGENT_SCOPE_NAMES:
                    raise GatewayError(400, "bad_request", f"未知的权限范围：{sid}")
                wanted.add(sid)
            scopes = [sid for sid in AGENT_SCOPE_IDS if sid in wanted]

            self._prune_agent_keys(now)
            existing = {rec["id"] for rec in self._agent_keys}
            kid = secrets.token_hex(4)
            while kid in existing:
                kid = secrets.token_hex(4)
            plain = f"{AGENT_KEY_PREFIX}{kid}_{secrets.token_urlsafe(32)}"
            rec = {
                "id": "ak_" + kid,
                "name": name,
                "prefix": plain[:12] + "…",
                "hash": hashlib.sha256(plain.encode("utf-8")).hexdigest(),
                "scopes": scopes,
                "created_at": now,
                "expires_at": now + ttl * 60,
                "revoked_at": 0,
                "last_used_at": 0,
                "requests": 0,
                "ok": 0,
                "failed": 0,
            }
            self._agent_keys.append(rec)
            self._save_agent_keys()
            self.log(f"生成临时高权限 Key「{name}」({rec['id']})，有效期 {ttl} 分钟，权限 {', '.join(scopes)}")
            result = self.public_agent_key(rec, now)
            result["key"] = plain  # 明文只在生成时返回一次
            return result

    def revoke_agent_key(self, key_id: str) -> dict:
        with self._lock:
            rec = self._find_agent_key(key_id)
            if rec is None:
                raise GatewayError(404, "agent_key_not_found", "临时 Key 不存在")
            if not int(rec.get("revoked_at", 0) or 0):
                rec["revoked_at"] = now_ts()
                self._save_agent_keys()
                self.log(f"吊销临时高权限 Key「{rec.get('name', '')}」({key_id})")
            return {"ok": True, "item": self.public_agent_key(rec)}

    def authenticate_agent_key(self, plain: str, touch: bool = True, client: str = "") -> dict:
        """校验临时高权限 Key（mgk_…）：无效/过期/已吊销分别抛 401 对应错误码；成功返回 Key 记录。"""
        plain = (plain or "").strip()
        if not plain:
            raise GatewayError(401, "unauthorized", "缺少临时 Key：请在请求头带上 X-API-Key 或 Authorization: Bearer")
        if not plain.startswith(AGENT_KEY_PREFIX):
            raise GatewayError(401, "unauthorized", "这不是临时高权限 Key（应以 mgk_ 开头）；调用发信接口请用 mgw_ 调用密钥")
        digest = hashlib.sha256(plain.encode("utf-8")).hexdigest()
        with self._lock:
            now = now_ts()
            matched = None
            for rec in self._agent_keys:
                if hmac_compare(digest, rec.get("hash", "")):
                    matched = rec
                    break
            if matched is None:
                raise GatewayError(401, "unauthorized", "临时 Key 无效")
            status = self.agent_key_status(matched, now)
            if status == "revoked":
                raise GatewayError(401, "agent_key_revoked", "临时 Key 已被吊销")
            if status == "expired":
                raise GatewayError(401, "agent_key_expired", "临时 Key 已过期，请重新生成")
            if touch:
                matched["last_used_at"] = now
                matched["requests"] = int(matched.get("requests", 0) or 0) + 1
                if client:
                    matched["last_client"] = str(client)[:64]
                self._save_agent_keys()
            return dict(matched)

    def require_agent_scope(self, rec: dict, scope: str) -> None:
        if scope not in (rec.get("scopes") or []):
            label = AGENT_SCOPE_NAMES.get(scope, scope)
            raise GatewayError(403, "forbidden", f"临时 Key 缺少权限：{label}（{scope}）")

    def _record_agent_send(self, key_id: str, success: bool) -> None:
        rec = self._find_agent_key(key_id)
        if rec is None:
            return
        field = "ok" if success else "failed"
        rec[field] = int(rec.get(field, 0) or 0) + 1
        self._save_agent_keys()

    # ------------------------- 选号与均衡 -------------------------
    def _eligible(self, exclude: set[str] | None = None):
        exclude = exclude or set()
        now = now_ts()
        out: list[dict] = []
        reasons = {"disabled": 0, "cooldown": 0, "quota": 0}
        for acc in self._accounts:
            st = self._astat(acc["id"])
            if not acc.get("enabled", True):
                reasons["disabled"] += 1
                continue
            if acc["id"] in exclude:
                continue
            if int(st.get("cooldown_until", 0) or 0) > now:
                reasons["cooldown"] += 1
                continue
            limit = int(acc.get("daily_limit") or 0)
            if limit > 0 and int(st.get("today_ok", 0)) >= limit:
                reasons["quota"] += 1
                continue
            out.append(acc)
        return out, reasons

    def _weights(self, cands: list[dict]) -> dict[str, int]:
        known: list[int] = []
        for acc in cands:
            limit = int(acc.get("daily_limit") or 0)
            if limit > 0:
                remaining = limit - int(self._astat(acc["id"]).get("today_ok", 0))
                known.append(max(1, remaining))
        avg_unknown = max(1, round(sum(known) / len(known))) if known else 1
        weights: dict[str, int] = {}
        for acc in cands:
            limit = int(acc.get("daily_limit") or 0)
            if limit > 0:
                weights[acc["id"]] = max(1, limit - int(self._astat(acc["id"]).get("today_ok", 0)))
            else:
                weights[acc["id"]] = avg_unknown if known else 1
        return weights

    def _pick(self, cands: list[dict]) -> dict:
        """平滑加权轮询：额度多的账号按剩余额度比例被选中；额度全未知时等价于严格交替轮询。"""
        weights = self._weights(cands)
        total = sum(weights.values())
        best = cands[0]
        best_val = None
        for acc in cands:
            cur = self._rr.get(acc["id"], 0) + weights[acc["id"]]
            self._rr[acc["id"]] = cur
            if best_val is None or cur > best_val:
                best_val = cur
                best = acc
        self._rr[best["id"]] = self._rr.get(best["id"], 0) - total
        return best

    def resolve_account(self, ref: str) -> dict | None:
        ref = str(ref or "").strip()
        if not ref:
            return None
        low = ref.lower()
        for acc in self._accounts:
            if acc["id"] == ref:
                return acc
        for acc in self._accounts:
            if acc.get("email", "").lower() == low:
                return acc
        for acc in self._accounts:
            if (acc.get("name") or "").strip().lower() == low:
                return acc
        return None

    # ------------------------- 发送参数处理 -------------------------
    def _normalize_send(self, raw: dict) -> dict:
        if not isinstance(raw, dict):
            raise GatewayError(400, "bad_request", "请求体应为 JSON 对象")
        to = parse_addr_list(raw.get("to", raw.get("recipient", raw.get("recipients"))), "to", required=True)
        cc = parse_addr_list(raw.get("cc"), "cc")
        bcc = parse_addr_list(raw.get("bcc"), "bcc")
        if len(to) + len(cc) + len(bcc) > MAX_RECIPIENTS:
            raise GatewayError(400, "bad_request", f"收件人总数最多 {MAX_RECIPIENTS} 个")
        subject = _short_text(raw.get("subject", ""), "subject", MAX_SUBJECT_LEN)
        if not subject:
            raise GatewayError(400, "bad_request", "缺少邮件主题 subject")
        text = raw.get("text")
        html = raw.get("html")
        if text is not None and not isinstance(text, str):
            text = str(text)
        if html is not None and not isinstance(html, str):
            html = str(html)
        if text is not None and not text.strip():
            text = None
        if html is not None and not html.strip():
            html = None
        if text is None and html is None:
            raise GatewayError(400, "bad_request", "text 与 html 至少填一个（邮件正文）")

        ref = raw.get("from") or raw.get("account") or raw.get("from_account") or raw.get("from_email") or ""
        ref = str(ref).strip()

        from_name = raw.get("from_name", raw.get("sender_name"))
        from_name = None if from_name is None else _short_text(from_name, "from_name", 60)

        attachments: list[dict] = []
        total = 0
        raw_atts = raw.get("attachments") or []
        if not isinstance(raw_atts, list):
            raise GatewayError(400, "bad_request", "attachments 应为数组")
        for idx, att in enumerate(raw_atts):
            if not isinstance(att, dict):
                raise GatewayError(400, "bad_request", f"第 {idx + 1} 个附件格式不正确")
            filename = _short_text(att.get("filename") or f"attachment-{idx + 1}", "附件文件名", 200) or f"attachment-{idx + 1}"
            b64 = att.get("content_base64")
            if b64 is None:
                b64 = att.get("content")
            if not isinstance(b64, str) or not b64.strip():
                raise GatewayError(400, "bad_request", f"附件 {filename} 缺少 content_base64")
            cleaned = b64.strip()
            if cleaned.lower().startswith("data:") and "," in cleaned:
                cleaned = cleaned.split(",", 1)[1]  # 允许直接贴 data URL
            cleaned = re.sub(r"\s+", "", cleaned)
            try:
                data = base64.b64decode(cleaned, validate=True)
            except Exception:  # noqa: BLE001
                raise GatewayError(400, "bad_request", f"附件 {filename} 不是有效的 Base64")
            if not cleaned:
                raise GatewayError(400, "bad_request", f"附件 {filename} 内容为空")
            total += len(data)
            if total > MAX_ATTACHMENT_TOTAL:
                raise GatewayError(400, "bad_request", "附件总大小不能超过 10 MB")
            ctype = str(att.get("content_type") or "application/octet-stream").strip().lower()
            if "/" not in ctype:
                ctype = "application/octet-stream"
            attachments.append({"filename": filename, "data": data, "content_type": ctype})

        return {
            "to": to, "cc": cc, "bcc": bcc, "subject": subject,
            "text": text, "html": html, "account_ref": ref,
            "from_name": from_name, "attachments": attachments,
        }

    # ------------------------- 真正的 SMTP 发送 -------------------------
    def _smtp_send(self, acc: dict, p: dict):
        """返回 (ok, message_id, error_text)。任何异常都转成可读的错误字符串。"""
        host = (acc.get("smtp_host") or "").strip()
        port = int(acc.get("smtp_port") or 0)
        sec = acc.get("security") or "ssl"
        username = acc.get("username") or acc.get("email") or ""
        password = acc.get("password") or ""
        sender = acc.get("email") or ""
        if not host or not port:
            return False, "", "账号缺少 SMTP 服务器或端口"
        if not password:
            return False, "", "账号未填写授权码/密码"

        from email.message import EmailMessage

        msg = EmailMessage()
        from_name = p.get("from_name")
        if from_name is None:
            from_name = acc.get("from_name") or ""
        msg["From"] = email.utils.formataddr((from_name, sender)) if from_name else sender
        msg["To"] = ", ".join(p["to"])
        if p.get("cc"):
            msg["Cc"] = ", ".join(p["cc"])
        msg["Subject"] = p["subject"]
        msg["Date"] = email.utils.formatdate(localtime=True)
        domain = sender.split("@")[-1] if "@" in sender else "localhost"
        msg["Message-ID"] = email.utils.make_msgid(domain=domain)

        text, html = p.get("text"), p.get("html")
        if text is not None:
            msg.set_content(text)
        else:
            plain = re.sub(r"<[^>]+>", " ", html or "")
            plain = re.sub(r"\s+", " ", plain).strip() or " "
            msg.set_content(plain)
        if html is not None:
            msg.add_alternative(html, subtype="html")
        for att in p.get("attachments") or []:
            maintype, _, subtype = att["content_type"].partition("/")
            msg.add_attachment(att["data"], maintype=maintype or "application", subtype=subtype or "octet-stream",
                               filename=att["filename"])

        rcpts = p["to"] + p.get("cc", []) + p.get("bcc", [])
        server = None
        try:
            ctx = ssl.create_default_context()
            if sec == "ssl":
                server = smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT, context=ctx)
            else:
                server = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT)
                server.ehlo()
                if sec == "starttls":
                    server.starttls(context=ctx)
                    server.ehlo()
            if username:
                server.login(username, password)
            server.send_message(msg, from_addr=sender, to_addrs=rcpts)
            return True, msg.get("Message-ID", ""), ""
        except smtplib.SMTPAuthenticationError as exc:
            return False, "", f"SMTP 认证失败（授权码/密码错误或已失效）：{_exc_text(exc)}"
        except smtplib.SMTPRecipientsRefused as exc:
            return False, "", f"收件人被拒收：{_exc_text(exc)}"
        except smtplib.SMTPSenderRefused as exc:
            return False, "", f"发件人被拒（常见于 From 与登录账号不一致或账号受限）：{_exc_text(exc)}"
        except smtplib.SMTPResponseException as exc:
            detail = exc.smtp_error
            if isinstance(detail, bytes):
                detail = detail.decode("utf-8", "replace")
            return False, "", f"SMTP 服务器拒绝（{exc.smtp_code}）：{detail}"
        except (socket.timeout, TimeoutError):
            return False, "", f"连接 SMTP 服务器超时（{host}:{port}）"
        except ssl.SSLError as exc:
            return False, "", f"SSL/TLS 握手失败（检查端口与加密方式是否匹配）：{_exc_text(exc)}"
        except smtplib.SMTPException as exc:
            return False, "", f"SMTP 错误：{_exc_text(exc)}"
        except OSError as exc:
            return False, "", f"无法连接 SMTP 服务器 {host}:{port}：{_exc_text(exc)}"
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:  # noqa: BLE001
                    try:
                        server.close()
                    except Exception:  # noqa: BLE001
                        pass

    # ------------------------- 发送主流程 -------------------------
    def send(self, params: dict, api_key: dict | None = None, source: str = "api") -> dict:
        p = self._normalize_send(params)
        fixed_account = None
        with self._lock:
            self._roll_day()
            ref = p["account_ref"]
            if ref:
                acc = self.resolve_account(ref)
                if acc is None:
                    raise GatewayError(400, "account_not_found", f"找不到指定发件账号：{ref}")
                if not acc.get("enabled", True):
                    raise GatewayError(400, "account_disabled", f"指定账号已停用：{acc['name']}")
                fixed_account = acc
                mode = "fixed"
                max_attempts = 1
            else:
                mode = "auto"
                max_attempts = self.settings.int("MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS)
                if max_attempts < 1:
                    max_attempts = 1

        started = time.time()
        request_id = "s_" + secrets.token_hex(5)
        tried: list[str] = []
        attempts: list[dict] = []
        reasons = {"disabled": 0, "cooldown": 0, "quota": 0}
        success_acc = None
        success_mid = ""

        while True:
            with self._lock:
                self._roll_day()
                if mode == "fixed":
                    cand = None if tried else fixed_account
                else:
                    cands, reasons = self._eligible(exclude=set(tried))
                    cand = self._pick(cands) if cands else None
            if cand is None:
                break
            tried.append(cand["id"])
            t0 = time.time()
            ok, mid, err = self._smtp_send(cand, p)
            ms = int((time.time() - t0) * 1000)
            attempts.append({"account_id": cand["id"], "account_name": cand.get("name", ""),
                             "account_email": cand.get("email", ""), "ok": ok, "error": err, "ms": ms})
            with self._lock:
                st = self._astat(cand["id"])
                st["requests"] = int(st.get("requests", 0)) + 1
                st["last_used_at"] = now_ts()
                if ok:
                    st["ok"] = int(st.get("ok", 0)) + 1
                    st["today_ok"] = int(st.get("today_ok", 0)) + 1
                    st["last_ok_at"] = now_ts()
                    st["last_error"] = ""
                    st["consecutive_fail"] = 0
                    st["cooldown_until"] = 0
                else:
                    st["failed"] = int(st.get("failed", 0)) + 1
                    st["today_fail"] = int(st.get("today_fail", 0)) + 1
                    st["last_error"] = err
                    st["last_error_at"] = now_ts()
                    st["consecutive_fail"] = int(st.get("consecutive_fail", 0)) + 1
                    cooldown_min = self.settings.int("COOLDOWN_MINUTES", DEFAULT_COOLDOWN_MINUTES)
                    if cooldown_min > 0:
                        st["cooldown_until"] = now_ts() + cooldown_min * 60
                self._save_stats()
            if ok:
                success_acc, success_mid = cand, mid
                break
            if mode == "fixed" or len(tried) >= max_attempts:
                break

        duration_ms = int((time.time() - started) * 1000)
        last_attempt = attempts[-1] if attempts else None
        success = success_acc is not None

        # 汇总统计（每次请求记一次）
        with self._lock:
            totals = self._stats["totals"]
            totals["requests"] = int(totals.get("requests", 0)) + 1
            totals["ok" if success else "failed"] = int(totals.get("ok" if success else "failed", 0)) + 1
            if success:
                self._stats["today_ok"] = int(self._stats.get("today_ok", 0)) + 1
            else:
                self._stats["today_failed"] = int(self._stats.get("today_failed", 0)) + 1
            if api_key:
                if api_key.get("kind") == "agent":
                    # 临时高权限 Key：requests 已在鉴权时计数，这里只记成功/失败
                    self._record_agent_send(api_key.get("id", ""), success)
                else:
                    ks = self._kstat(api_key["id"])
                    ks["requests"] = int(ks.get("requests", 0)) + 1
                    ks["ok" if success else "failed"] = int(ks.get("ok" if success else "failed", 0)) + 1
                    ks["today_ok" if success else "today_failed"] = int(ks.get("today_ok" if success else "today_failed", 0)) + 1
                    ks["last_used_at"] = now_ts()
            self._save_stats()

        last_account = success_acc if success_acc is not None else None
        if last_account is None and attempts:
            last_account = {"id": attempts[-1]["account_id"], "name": attempts[-1]["account_name"], "email": attempts[-1]["account_email"]}
        last_account = last_account or {"id": "", "name": "", "email": ""}
        api_key_info = None
        session_info = None
        if api_key:
            api_key_info = dict({"id": api_key["id"], "name": api_key.get("name", "")},
                                **({"kind": "agent"} if api_key.get("kind") == "agent" else {}))
            if api_key.get("kind") != "agent":
                with self._lock:
                    for s in self._sessions:
                        if s.get("key_id") == api_key["id"]:
                            session_info = {"id": s["id"], "name": s.get("name", ""), "display_name": s.get("display_name") or s.get("name", "")}
                            break
        record = {
            "id": request_id,
            "ts": now_ts(),
            "time": fmt_time(now_ts()),
            "ok": success,
            "status": "ok" if success else "failed",
            "mode": mode,
            "source": source,
            "account_id": last_account.get("id", ""),
            "account_name": last_account.get("name", ""),
            "account_email": last_account.get("email", ""),
            "from": last_account.get("email", ""),
            "to": p["to"],
            "cc": p["cc"],
            "bcc": p["bcc"],
            "subject": p["subject"],
            "message_id": success_mid,
            "error": "" if success else ((last_attempt or {}).get("error") or self._empty_pool_message(reasons)["message"]),
            "attempts": attempts,
            "duration_ms": duration_ms,
            "api_key": api_key_info,
            "session": session_info,
        }
        self._append_history(record)

        if success:
            acc = success_acc
            limit = int(acc.get("daily_limit") or 0)
            today_ok = int(self._astat(acc["id"]).get("today_ok", 0))
            self.log(f"发送成功 {request_id} 账号={acc.get('name')} <{acc.get('email')}> 收件人={','.join(p['to'])} 尝试={len(attempts)} 耗时={duration_ms}ms")
            return {
                "ok": True,
                "id": request_id,
                "mode": mode,
                "account": {"id": acc["id"], "name": acc.get("name", ""), "email": acc.get("email", "")},
                "message_id": success_mid,
                "attempts": attempts,
                "quota": {
                    "daily_limit": limit,
                    "today_ok": today_ok,
                    "remaining": max(0, limit - today_ok) if limit > 0 else None,
                },
            }

        if attempts:
            err = last_attempt["error"] if last_attempt else "发送失败"
            self.log(f"发送失败 {request_id} 尝试={len(attempts)} 最后错误={err}", "WARN")
            raise GatewayError(502, "send_failed", f"发送失败：{err}", {"id": request_id, "attempts": attempts})

        info = self._empty_pool_message(reasons)
        self.log(f"发送被拒 {request_id}：{info['message']}", "WARN")
        raise GatewayError(info["status"], info["code"], info["message"], {"id": request_id})

    def _empty_pool_message(self, reasons: dict) -> dict:
        enabled = [a for a in self._accounts if a.get("enabled", True)]
        if not self._accounts or not enabled:
            return {"status": 503, "code": "no_account", "message": "还没有配置可用的发件账号，请先在管理界面添加邮箱授权码"}
        if reasons.get("quota", 0) > 0 and reasons.get("cooldown", 0) == 0:
            return {"status": 429, "code": "quota_exhausted", "message": "所有账号今日额度已用完，明天 00:00 自动重置"}
        now = now_ts()
        earliest = 0
        for acc in enabled:
            until = int(self._astat(acc["id"]).get("cooldown_until", 0) or 0)
            if until > now and (earliest == 0 or until < earliest):
                earliest = until
        wait = max(1, earliest - now) if earliest else 0
        extra = f"，约 {wait} 秒后可重试" if wait else ""
        return {"status": 503, "code": "all_cooldown", "message": f"所有账号都在失败冷却中{extra}"}

    # ------------------------- 历史记录 -------------------------
    def _append_history(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False)
        try:
            with open(self.history_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            if os.path.getsize(self.history_path) > HISTORY_ROTATE_BYTES:
                self._rotate_history()
        except OSError as exc:
            self.log(f"写入发送历史失败：{exc}", "WARN")

    def _rotate_history(self) -> None:
        try:
            with open(self.history_path, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
            keep = lines[-MAX_HISTORY_LINES:]
            atomic_write_text(self.history_path, "".join(keep), 0o600)
        except OSError:
            pass

    def list_history(self, limit: int = 100, account: str = "", status: str = "", session: str = "") -> list[dict]:
        limit = max(1, min(1000, int(limit or 100)))
        try:
            with open(self.history_path, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()[-MAX_HISTORY_LINES:]
        except OSError:
            return []
        out: list[dict] = []
        account = (account or "").strip().lower()
        status = (status or "").strip().lower()
        session = (session or "").strip()
        sess_key = None
        if session:
            with self._lock:
                srec = self._find_session(session)
            if srec is None:
                return []
            sess_key = srec.get("key_id", "")
        for raw in reversed(lines):
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if status and str(rec.get("status", "")).lower() != status:
                continue
            if session:
                rec_key = str((rec.get("api_key") or {}).get("id") or "")
                rec_sess = str((rec.get("session") or {}).get("id") or "")
                if rec_key != sess_key and not (rec_sess and rec_sess == session):
                    continue
            if account:
                ids = [(rec.get("account_id") or "").lower(), (rec.get("account_email") or "").lower(), (rec.get("account_name") or "").lower()]
                tried_ids = [str((a or {}).get("account_id", "")).lower() for a in rec.get("attempts") or []]
                tried_emails = [str((a or {}).get("account_email", "")).lower() for a in rec.get("attempts") or []]
                if account not in ids and account not in tried_ids and account not in tried_emails:
                    continue
            out.append(rec)
            if len(out) >= limit:
                break
        return out

    # ------------------------- 统计与设置视图 -------------------------
    def stats_view(self) -> dict:
        with self._lock:
            self._roll_day()
            accounts = [self.public_account(a) for a in self._accounts]
            totals = self._stats["totals"]
            known = [a for a in accounts if a["daily_limit"] > 0]
            return {
                "day": self._stats.get("day", today_str()),
                "totals": {
                    "requests": int(totals.get("requests", 0)),
                    "ok": int(totals.get("ok", 0)),
                    "failed": int(totals.get("failed", 0)),
                    "today_ok": int(self._stats.get("today_ok", 0)),
                    "today_failed": int(self._stats.get("today_failed", 0)),
                },
                "accounts": [
                    {
                        "id": a["id"], "name": a["name"], "email": a["email"], "status": a["status"],
                        "enabled": a["enabled"], "daily_limit": a["daily_limit"], "stats": a["stats"],
                    }
                    for a in accounts
                ],
                "known_remaining": sum((a["stats"]["remaining"] or 0) for a in known),
                "has_known_limits": bool(known),
                "keys": [self.public_key(k) for k in self._keys],
            }

    def settings_view(self) -> dict:
        return {
            "api_enabled": self.settings.bool("API_ENABLED", True),
            "api_bind": self.settings.get("API_BIND", DEFAULT_API_BIND) or DEFAULT_API_BIND,
            "api_port": self.settings.int("API_PORT", DEFAULT_API_PORT) or DEFAULT_API_PORT,
            "smtp_enabled": self.settings.bool("SMTP_ENABLED", True),
            "smtp_bind": self.settings.get("SMTP_BIND", DEFAULT_SMTP_IN_BIND) or DEFAULT_SMTP_IN_BIND,
            "smtp_port": self.settings.int("SMTP_PORT", DEFAULT_SMTP_IN_PORT) or DEFAULT_SMTP_IN_PORT,
            "cooldown_minutes": self.settings.int("COOLDOWN_MINUTES", DEFAULT_COOLDOWN_MINUTES),
            "max_attempts": self.settings.int("MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS),
            "public_url": self.settings.get("PUBLIC_URL", ""),
        }

    def save_settings(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise GatewayError(400, "bad_request", "请求体应为 JSON 对象")
        updates: dict[str, str] = {}
        if "api_enabled" in payload:
            updates["API_ENABLED"] = "1" if _as_bool(payload.get("api_enabled"), True) else "0"
        if "api_bind" in payload:
            bind = _short_text(payload.get("api_bind", ""), "监听地址", 64) or DEFAULT_API_BIND
            if not re.match(r"^[A-Za-z0-9\.\:\-]+$", bind):
                raise GatewayError(400, "bad_request", "监听地址格式不正确（如 0.0.0.0 或 127.0.0.1）")
            updates["API_BIND"] = bind
        if "api_port" in payload:
            port = _as_int(payload.get("api_port"), "API 端口", 1024, 65535)
            updates["API_PORT"] = str(port)
        if "smtp_enabled" in payload:
            updates["SMTP_ENABLED"] = "1" if _as_bool(payload.get("smtp_enabled"), True) else "0"
        if "smtp_bind" in payload:
            smtp_bind = _short_text(payload.get("smtp_bind", ""), "SMTP 监听地址", 64) or DEFAULT_SMTP_IN_BIND
            if not re.match(r"^[A-Za-z0-9\.\:\-]+$", smtp_bind):
                raise GatewayError(400, "bad_request", "SMTP 监听地址格式不正确（如 0.0.0.0 或 127.0.0.1）")
            updates["SMTP_BIND"] = smtp_bind
        if "smtp_port" in payload:
            smtp_port = _as_int(payload.get("smtp_port"), "SMTP 收信端口", 1024, 65535)
            updates["SMTP_PORT"] = str(smtp_port)
        # 合并后的发信 API 端口与 SMTP 收信端口不能冲突（同一地址族且端口相同会有一个起不来）
        merged = dict(self.settings._values)
        merged.update(updates)
        if str(merged.get("API_ENABLED", "1")) in ("1", "true", "True") and str(merged.get("SMTP_ENABLED", "1")) in ("1", "true", "True"):
            api_bind = merged.get("API_BIND", DEFAULT_API_BIND) or DEFAULT_API_BIND
            smtp_bind = merged.get("SMTP_BIND", DEFAULT_SMTP_IN_BIND) or DEFAULT_SMTP_IN_BIND
            api_port = str(merged.get("API_PORT", DEFAULT_API_PORT))
            smtp_port = str(merged.get("SMTP_PORT", DEFAULT_SMTP_IN_PORT))
            if api_port == smtp_port and (api_bind == smtp_bind or "0.0.0.0" in (api_bind, smtp_bind)):
                raise GatewayError(400, "bad_request", f"SMTP 收信端口不能与发信 API 端口相同（都是 {api_port}），请换一个端口（如 2525）")
        if "cooldown_minutes" in payload:
            updates["COOLDOWN_MINUTES"] = str(_as_int(payload.get("cooldown_minutes"), "失败冷却时长", 0, 1440))
        if "max_attempts" in payload:
            updates["MAX_ATTEMPTS"] = str(_as_int(payload.get("max_attempts"), "失败重试次数", 1, 20))
        if "public_url" in payload:
            updates["PUBLIC_URL"] = _short_text(payload.get("public_url", ""), "对外访问地址", 200)
        self.settings.update(updates)
        self.log(f"更新设置：{', '.join(f'{k}={v}' for k, v in updates.items()) or '（无变化）'}")
        return self.settings_view()

    def overview(self) -> dict:
        with self._lock:
            self._roll_day()
            accounts = [self.public_account(a) for a in self._accounts]
            keys = [self.public_key(k) for k in self._keys]
            sessions = [self.public_session(s) for s in self._sessions]
            totals = self._stats["totals"]
            enabled = [a for a in accounts if a["enabled"]]
            ready = [a for a in enabled if a["status"] == "ready"]
            known = [a for a in accounts if a["daily_limit"] > 0]
            api_status = dict(self.api_status)
            if self.settings.bool("API_ENABLED", True) and not api_status.get("preview"):
                api_status["enabled"] = True
            smtp_status = dict(self.smtp_status)
            if self.settings.bool("SMTP_ENABLED", True) and not smtp_status.get("preview"):
                smtp_status["enabled"] = True
            return {
                "ok": True,
                "app": APP_NAME,
                "version": APP_VERSION,
                "server": {
                    "time": fmt_time(now_ts()),
                    "today": self._stats.get("day", today_str()),
                    "tz": os.environ.get("TZ", ""),
                    "hostname": socket.gethostname(),
                },
                "api": api_status,
                "smtp": smtp_status,
                "summary": {
                    "accounts_total": len(accounts),
                    "accounts_enabled": len(enabled),
                    "accounts_ready": len(ready),
                    "today_ok": int(self._stats.get("today_ok", 0)),
                    "today_failed": int(self._stats.get("today_failed", 0)),
                    "requests": int(totals.get("requests", 0)),
                    "ok": int(totals.get("ok", 0)),
                    "failed": int(totals.get("failed", 0)),
                    "keys": len(keys),
                    "sessions": len(sessions),
                    "sessions_enabled": len([s for s in sessions if s["enabled"]]),
                    "known_remaining": sum((a["stats"]["remaining"] or 0) for a in known),
                    "has_known_limits": bool(known),
                },
                "accounts": accounts,
                "keys": keys,
                "sessions": sessions,
                "recent": self.list_history(limit=20),
            }


def hmac_compare(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def resolve_data_dir() -> str:
    for key in ("MAIL_GATEWAY_DATA_DIR", "TRIM_PKGVAR"):
        val = (os.environ.get(key) or "").strip()
        if val:
            return val
    return os.path.join(os.path.expanduser("~"), ".mail-gateway")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog=APP_NAME, description="邮件网关：多邮箱授权码池 + 发信 API")
    parser.add_argument("--daemon", action="store_true", help="以守护进程方式运行：只监听飞牛统一网关 unix socket（+可选发信 API 端口）")
    parser.add_argument("--web", action="store_true", help="本地调试：额外监听 TCP 管理界面（默认 127.0.0.1:18080）")
    parser.add_argument("--web-host", default="127.0.0.1", help="--web 时的监听地址")
    parser.add_argument("--web-port", type=int, default=18080, help="--web 时的监听端口（0 表示随机）")
    parser.add_argument("--data-dir", default="", help="数据目录（默认 MAIL_GATEWAY_DATA_DIR / TRIM_PKGVAR）")
    parser.add_argument("--version", action="store_true", help="打印版本号")
    args = parser.parse_args(argv)

    if args.version:
        print(f"{APP_NAME} {APP_VERSION}")
        return 0

    data_dir = args.data_dir or resolve_data_dir()
    os.makedirs(os.path.join(data_dir, "logs"), exist_ok=True)
    log = Logger(os.path.join(data_dir, "logs", "mail-gateway.log"), echo=False)
    log(f"启动 {APP_NAME} v{APP_VERSION}，数据目录 {data_dir}，python {sys.version.split()[0]}，arch {os.uname().machine if hasattr(os, 'uname') else sys.platform}")

    try:
        gw = Gateway(data_dir, log)
    except Exception as exc:  # noqa: BLE001
        log(f"加载数据失败：{exc}\n{traceback.format_exc()}", "ERROR")
        return 1

    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    # 以 `python mail_gateway.py` 启动时本模块名是 __main__；注册成 mail_gateway 别名，
    # 保证 mail_gateway_web 里 `from mail_gateway import GatewayError` 拿到的是同一个类，
    # 否则业务异常（如 502 发送失败）不会被 web 层的 except GatewayError 捕获而变成 500。
    sys.modules.setdefault("mail_gateway", sys.modules[__name__])
    try:
        import mail_gateway_web as web
    except Exception as exc:  # noqa: BLE001
        log(f"加载 Web 模块失败：{exc}\n{traceback.format_exc()}", "ERROR")
        return 1

    servers = None
    try:
        if args.web:
            servers = web.start_servers(gw, log, host=args.web_host, port=args.web_port, bind_sockets=False,
                                        api_tcp=False, tcp=True)
        else:
            servers = web.start_servers(gw, log, bind_sockets=True, api_tcp=True, smtp_tcp=True, tcp=False)
    except Exception as exc:  # noqa: BLE001
        log(f"启动服务失败：{exc}\n{traceback.format_exc()}", "ERROR")
        return 1

    stop_event = threading.Event()

    def _on_signal(signum, _frame):
        log(f"收到信号 {signum}，准备退出")
        stop_event.set()

    try:
        signal.signal(signal.SIGTERM, _on_signal)
        signal.signal(signal.SIGINT, _on_signal)
    except (ValueError, OSError):
        pass

    try:
        while not stop_event.wait(1.0):
            pass
    finally:
        try:
            servers.shutdown_all()
        except Exception:  # noqa: BLE001
            pass
        log("已退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())