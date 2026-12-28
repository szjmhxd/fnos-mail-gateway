#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""邮件网关单元测试（纯标准库 unittest，不依赖第三方包）。

运行：python -m unittest discover -s tests -v
"""

import base64
import json
import os
import smtplib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from email.message import EmailMessage

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vendor", "app"))

import mail_gateway as mg  # noqa: E402
import mail_gateway_web as web  # noqa: E402

# 测试里伪装上游发信会把 smtplib.SMTP 替换成 FakeSMTP；先留住真正的客户端类，供 SMTP 收信测试当客户端用
REAL_SMTP = smtplib.SMTP


class FakeSMTP:
    """替代 smtplib.SMTP_SSL / SMTP 的假服务器。"""

    sent: list = []
    fail_hosts: dict = {}   # host -> exception instance / callable
    bad_auth: set = set()   # username -> 抛认证失败

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host
        self.port = port
        failure = FakeSMTP.fail_hosts.get(host)
        if failure is not None:
            raise failure if isinstance(failure, Exception) else failure()

    def ehlo(self):
        return 250, b"ok"

    def starttls(self, context=None):
        return 220, b"ready"

    def login(self, username, password):
        if username in FakeSMTP.bad_auth:
            raise smtplib.SMTPAuthenticationError(535, b"authentication failed")

    def send_message(self, msg, from_addr=None, to_addrs=None):
        FakeSMTP.sent.append({"host": self.host, "port": self.port, "from": from_addr,
                              "to": list(to_addrs or []), "msg": msg})

    def quit(self):
        pass

    def close(self):
        pass


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class BaseCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = self.tmp.name
        FakeSMTP.sent = []
        FakeSMTP.fail_hosts = {}
        FakeSMTP.bad_auth = set()
        self._orig_ssl = mg.smtplib.SMTP_SSL
        self._orig_smtp = mg.smtplib.SMTP
        mg.smtplib.SMTP_SSL = FakeSMTP
        mg.smtplib.SMTP = FakeSMTP
        self.gw = mg.Gateway(self.data_dir)

    def tearDown(self):
        mg.smtplib.SMTP_SSL = self._orig_ssl
        mg.smtplib.SMTP = self._orig_smtp
        self.tmp.cleanup()

    def add(self, **kw):
        payload = {"name": "账号", "email": "a@163.com", "smtp_host": "smtp.163.com", "password": "code-a"}
        payload.update(kw)
        return self.gw.add_account(payload)

    def send(self, **kw):
        payload = {"to": "dest@qq.com", "subject": "测试", "text": "hello"}
        payload.update(kw)
        return self.gw.send(payload)


class AccountTests(BaseCase):
    def test_add_defaults_and_password_hidden(self):
        acc = self.add()
        self.assertEqual(acc["smtp_port"], 465)
        self.assertEqual(acc["security"], "ssl")
        self.assertEqual(acc["username"], "a@163.com")
        self.assertTrue(acc["has_password"])
        self.assertNotIn("password", acc)
        self.assertEqual(acc["status"], "ready")
        raw = json.load(open(self.gw.accounts_path, encoding="utf-8"))
        self.assertEqual(raw["accounts"][0]["password"], "code-a")

    def test_validation(self):
        with self.assertRaises(mg.GatewayError) as cm:
            self.add(email="not-an-email")
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(mg.GatewayError):
            self.add(smtp_host="")
        with self.assertRaises(mg.GatewayError):
            self.add(security="tls")
        with self.assertRaises(mg.GatewayError):
            self.add(daily_limit=-1)
        with self.assertRaises(mg.GatewayError):
            self.add(smtp_port=70000)

    def test_update_keeps_password_when_blank(self):
        acc = self.add()
        updated = self.gw.update_account(acc["id"], {"name": "改名", "password": "", "daily_limit": 10})
        self.assertEqual(updated["name"], "改名")
        self.assertEqual(updated["daily_limit"], 10)
        raw = json.load(open(self.gw.accounts_path, encoding="utf-8"))
        self.assertEqual(raw["accounts"][0]["password"], "code-a")

    def test_update_password_replaces(self):
        acc = self.add()
        self.gw.update_account(acc["id"], {"password": "new-code"})
        raw = json.load(open(self.gw.accounts_path, encoding="utf-8"))
        self.assertEqual(raw["accounts"][0]["password"], "new-code")

    def test_delete(self):
        acc = self.add()
        self.gw.delete_account(acc["id"])
        self.assertEqual(self.gw.list_accounts(), [])
        with self.assertRaises(mg.GatewayError):
            self.gw.delete_account(acc["id"])


class KeyTests(BaseCase):
    def test_create_verify_delete(self):
        created = self.gw.create_key({"name": "青龙"})
        plain = created["key"]
        self.assertTrue(plain.startswith("mgw_"))
        self.assertNotIn("hash", created)
        stored = json.load(open(self.gw.keys_path, encoding="utf-8"))["keys"][0]
        # 存的是哈希不是明文
        self.assertNotEqual(stored["hash"], plain)
        self.assertEqual(len(stored["hash"]), 64)
        self.assertNotIn(plain, json.dumps(stored))
        self.assertEqual(self.gw.verify_key(plain)["id"], created["id"])
        self.assertIsNone(self.gw.verify_key("mgw_wrong"))
        self.assertIsNone(self.gw.verify_key(""))
        self.gw.toggle_key(created["id"], False)
        self.assertIsNone(self.gw.verify_key(plain))
        self.gw.toggle_key(created["id"], True)
        self.assertIsNotNone(self.gw.verify_key(plain))
        self.gw.delete_key(created["id"])
        self.assertIsNone(self.gw.verify_key(plain))
        with self.assertRaises(mg.GatewayError):
            self.gw.delete_key(created["id"])


class BalanceTests(BaseCase):
    def test_round_robin_when_unknown_limits(self):
        a = self.add(name="A", email="a@163.com")
        b = self.add(name="B", email="b@163.com")
        c = self.add(name="C", email="c@163.com")
        picked = []
        for _ in range(9):
            res = self.send()
            picked.append(res["account"]["name"])
        self.assertEqual(picked, ["A", "B", "C", "A", "B", "C", "A", "B", "C"])

    def test_weighted_by_remaining_quota(self):
        self.add(name="大额度", email="big@163.com", daily_limit=3)
        self.add(name="小额度", email="small@163.com", daily_limit=1)
        counts = {"大额度": 0, "小额度": 0}
        for _ in range(4):
            res = self.send()
            counts[res["account"]["name"]] += 1
        self.assertEqual(counts, {"大额度": 3, "小额度": 1})
        # 两个账号今日都满额 → 429
        with self.assertRaises(mg.GatewayError) as cm:
            self.send()
        self.assertEqual(cm.exception.status, 429)
        self.assertEqual(cm.exception.code, "quota_exhausted")

    def test_mixed_known_and_unknown(self):
        self.add(name="已知", email="known@163.com", daily_limit=10)
        self.add(name="未知", email="unknown@163.com")
        counts = {"已知": 0, "未知": 0}
        for _ in range(10):
            counts[self.send()["account"]["name"]] += 1
        # 未知额度账号按已知账号平均剩余（约 10）参与，两边都有机会被选中
        self.assertGreater(counts["未知"], 0)
        self.assertGreater(counts["已知"], 0)

    def test_disabled_account_skipped(self):
        a = self.add(name="A", email="a@163.com")
        self.add(name="B", email="b@163.com", enabled=False)
        for _ in range(4):
            self.assertEqual(self.send()["account"]["name"], "A")

    def test_cooldown_skipped_after_failure(self):
        a = self.add(name="A", email="a@163.com")
        b = self.add(name="B", email="b@qq.com", smtp_host="smtp.qq.com")
        FakeSMTP.fail_hosts["smtp.163.com"] = OSError("connection refused")
        res = self.send()
        # A 失败 → 冷却 → 自动切到 B
        self.assertEqual(res["account"]["name"], "B")
        self.assertEqual(len(res["attempts"]), 2)
        self.assertFalse(res["attempts"][0]["ok"])
        self.assertTrue(res["attempts"][1]["ok"])
        self.assertEqual(res["account"]["email"], "b@qq.com")
        st = self.gw.list_accounts()[0]["stats"]
        self.assertGreater(st["cooldown_until"], int(time.time()))

    def test_all_fail_returns_502(self):
        self.add(name="A", email="a@163.com")
        self.add(name="B", email="b@163.com")
        FakeSMTP.fail_hosts["smtp.163.com"] = OSError("connection refused")
        with self.assertRaises(mg.GatewayError) as cm:
            self.send()
        self.assertEqual(cm.exception.status, 502)
        self.assertEqual(cm.exception.code, "send_failed")
        # 两个账号都失败了，每个只尝试一次，不会重复尝试同一账号
        self.assertEqual(len(cm.exception.extra["attempts"]), 2)
        # 两个账号都进入冷却 → 503 all_cooldown
        with self.assertRaises(mg.GatewayError) as cm2:
            self.send()
        self.assertEqual(cm2.exception.status, 503)
        self.assertEqual(cm2.exception.code, "all_cooldown")

    def test_no_account(self):
        with self.assertRaises(mg.GatewayError) as cm:
            self.send()
        self.assertEqual(cm.exception.status, 503)
        self.assertEqual(cm.exception.code, "no_account")

    def test_bad_auth_friendly_error(self):
        self.add(name="A", email="a@163.com")
        FakeSMTP.bad_auth.add("a@163.com")
        with self.assertRaises(mg.GatewayError) as cm:
            self.send()
        self.assertIn("认证失败", cm.exception.message)


class SendTests(BaseCase):
    def test_fixed_account_send(self):
        a = self.add(name="A", email="a@163.com")
        self.add(name="B", email="b@163.com")
        res = self.send(account="b@163.com", cc="c@qq.com", bcc="d@qq.com", subject="指定发件")
        self.assertEqual(res["mode"], "fixed")
        self.assertEqual(res["account"]["email"], "b@163.com")
        sent = FakeSMTP.sent[-1]
        self.assertEqual(sent["host"], "smtp.163.com")
        self.assertEqual(sent["from"], "b@163.com")
        self.assertEqual(sent["to"], ["dest@qq.com", "c@qq.com", "d@qq.com"])
        msg = sent["msg"]
        self.assertEqual(msg["Subject"], "指定发件")
        self.assertIn("b@163.com", msg["From"])
        self.assertNotIn("d@qq.com", msg.get("To", ""))

    def test_fixed_account_not_found_and_disabled(self):
        self.add(name="A", email="a@163.com", enabled=False)
        with self.assertRaises(mg.GatewayError) as cm:
            self.send(from_="x@163.com") if False else self.send(account="x@163.com")
        self.assertEqual(cm.exception.code, "account_not_found")
        with self.assertRaises(mg.GatewayError) as cm:
            self.send(account="A")
        self.assertEqual(cm.exception.code, "account_disabled")

    def test_fixed_account_ignores_quota(self):
        acc = self.add(name="A", email="a@163.com", daily_limit=1)
        self.send(account=acc["id"])
        # 固定账号即使今日额度已满也照发（用户明确指定）
        res = self.send(account=acc["id"])
        self.assertEqual(res["quota"]["today_ok"], 2)

    def test_stats_and_history(self):
        a = self.add(name="A", email="a@163.com", daily_limit=5)
        key = self.gw.create_key({"name": "青龙"})
        key_rec = self.gw.verify_key(key["key"])
        self.gw.send({"to": "dest@qq.com", "subject": "第一封", "text": "hello"}, api_key=key_rec)
        FakeSMTP.fail_hosts["smtp.163.com"] = OSError("boom")
        with self.assertRaises(mg.GatewayError):
            self.gw.send({"to": "dest@qq.com", "subject": "第二封", "text": "hello"}, api_key=key_rec)
        stats = self.gw.stats_view()
        self.assertEqual(stats["totals"]["requests"], 2)
        self.assertEqual(stats["totals"]["ok"], 1)
        self.assertEqual(stats["totals"]["failed"], 1)
        self.assertEqual(stats["accounts"][0]["stats"]["today_ok"], 1)
        self.assertEqual(stats["accounts"][0]["stats"]["today_fail"], 1)
        self.assertIn("boom", stats["accounts"][0]["stats"]["last_error"])
        self.assertEqual(stats["keys"][0]["requests"], 2)
        self.assertEqual(stats["keys"][0]["ok"], 1)
        self.assertEqual(stats["keys"][0]["failed"], 1)
        logs = self.gw.list_history(limit=10)
        self.assertEqual(len(logs), 2)
        self.assertEqual(logs[0]["subject"], "第二封")
        self.assertEqual(logs[0]["status"], "failed")
        self.assertEqual(logs[1]["subject"], "第一封")
        self.assertEqual(logs[1]["account_email"], "a@163.com")
        self.assertEqual(logs[1]["api_key"]["name"], "青龙")
        self.assertEqual(len(self.gw.list_history(status="failed")), 1)
        self.assertEqual(len(self.gw.list_history(account="a@163.com")), 2)
        self.assertEqual(len(self.gw.list_history(account="nobody@x.com")), 0)

    def test_validation_errors(self):
        self.add()
        cases = [
            {"to": "bad-email", "subject": "s", "text": "t"},
            {"to": "", "subject": "s", "text": "t"},
            {"to": "a@qq.com", "text": "t"},
            {"to": "a@qq.com", "subject": "s"},
            {"to": "a@qq.com", "subject": "s", "text": "t", "attachments": [{"filename": "a.txt"}]},
            {"to": "a@qq.com", "subject": "s", "text": "t", "attachments": [{"filename": "a.txt", "content_base64": "@@@"}]},
        ]
        for payload in cases:
            with self.assertRaises(mg.GatewayError) as cm:
                self.gw.send(payload)
            self.assertEqual(cm.exception.status, 400, payload)

    def test_html_and_attachment(self):
        self.add()
        data = base64.b64encode(b"hello attachment").decode()
        res = self.send(to="a@qq.com, b@qq.com", html="<p>hi</p>", subject="带附件",
                        attachments=[{"filename": "a.txt", "content_base64": data, "content_type": "text/plain"}])
        self.assertTrue(res["ok"])
        sent = FakeSMTP.sent[-1]
        self.assertEqual(sent["to"], ["a@qq.com", "b@qq.com"])
        msg = sent["msg"]
        self.assertTrue(msg.is_multipart())

    def test_day_rollover_resets_today_counters(self):
        self.add(name="A", email="a@163.com", daily_limit=1)
        self.send()
        with self.assertRaises(mg.GatewayError):
            self.send()
        # 模拟跨天
        stats = json.load(open(self.gw.stats_path, encoding="utf-8"))
        stats["day"] = "2000-01-01"
        json.dump(stats, open(self.gw.stats_path, "w", encoding="utf-8"))
        gw2 = mg.Gateway(self.data_dir)
        res = gw2.send({"to": "dest@qq.com", "subject": "第二天", "text": "hi"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["quota"]["today_ok"], 1)


class SettingsTests(BaseCase):
    def test_settings_roundtrip_and_validation(self):
        view = self.gw.settings_view()
        self.assertEqual(view["api_port"], mg.DEFAULT_API_PORT)
        saved = self.gw.save_settings({"api_port": 19001, "cooldown_minutes": 10, "max_attempts": 2, "api_bind": "127.0.0.1"})
        self.assertEqual(saved["api_port"], 19001)
        self.assertEqual(saved["cooldown_minutes"], 10)
        self.assertEqual(saved["max_attempts"], 2)
        gw2 = mg.Gateway(self.data_dir)
        self.assertEqual(gw2.settings_view()["api_port"], 19001)
        self.assertEqual(gw2.settings.bool("API_ENABLED"), True)
        with self.assertRaises(mg.GatewayError):
            self.gw.save_settings({"api_port": 80})
        with self.assertRaises(mg.GatewayError):
            self.gw.save_settings({"api_bind": "bad bind!"})
        with self.assertRaises(mg.GatewayError):
            self.gw.save_settings({"cooldown_minutes": -1})

    def test_env_file_written_with_header(self):
        text = open(os.path.join(self.data_dir, "mail-gateway.env"), encoding="utf-8").read()
        self.assertIn("API_PORT=18765", text)
        self.assertIn("MAX_ATTEMPTS=3", text)


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = self.tmp.name
        FakeSMTP.sent = []
        FakeSMTP.fail_hosts = {}
        FakeSMTP.bad_auth = set()
        self._orig_ssl = mg.smtplib.SMTP_SSL
        self._orig_smtp = mg.smtplib.SMTP
        mg.smtplib.SMTP_SSL = FakeSMTP
        mg.smtplib.SMTP = FakeSMTP
        self.log = mg.Logger("", echo=False)
        self.gw = mg.Gateway(self.data_dir, self.log)
        self.gw.settings.update({"API_ENABLED": "0"})
        # 管理端（模拟飞牛网关）
        self.admin_srv = web._TCPServer(("127.0.0.1", 0), web.make_handler(self.gw, self.log, admin=True))
        self.admin_port = self.admin_srv.server_address[1]
        threading.Thread(target=self.admin_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        # 独立发信 API 端
        self.api_srv = web._TCPServer(("127.0.0.1", 0), web.make_handler(self.gw, self.log, admin=False))
        self.api_port = self.api_srv.server_address[1]
        threading.Thread(target=self.api_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def tearDown(self):
        for srv in (self.admin_srv, self.api_srv):
            srv.shutdown()
            srv.server_close()
        mg.smtplib.SMTP_SSL = self._orig_ssl
        mg.smtplib.SMTP = self._orig_smtp
        self.tmp.cleanup()

    def req(self, port, method, path, body=None, headers=None):
        url = f"http://127.0.0.1:{port}{path}"
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(request, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw.strip().startswith("{") else raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, json.loads(raw)

    def test_admin_flow_and_api_auth(self):
        # 管理端静态页面
        code, body = self.req(self.admin_port, "GET", "/")
        self.assertEqual(code, 200)
        self.assertIn("<html", body.lower())

        # 健康检查
        code, body = self.req(self.admin_port, "GET", "/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])

        # 新增账号
        code, body = self.req(self.admin_port, "POST", "/api/accounts", {
            "name": "163 主号", "email": "a@163.com", "smtp_host": "smtp.163.com",
            "smtp_port": 465, "security": "ssl", "password": "code-a", "daily_limit": 10,
        })
        self.assertEqual(code, 200, body)
        acc_id = body["item"]["id"]
        self.assertNotIn("password", body["item"])

        # 概览里账号在列且密码不回传
        code, ov = self.req(self.admin_port, "GET", "/api/overview")
        self.assertEqual(code, 200)
        self.assertEqual(ov["summary"]["accounts_total"], 1)
        self.assertNotIn("code-a", json.dumps(ov["accounts"]))
        self.assertNotIn('"password"', json.dumps(ov["accounts"]))

        # 创建 API Key
        code, body = self.req(self.admin_port, "POST", "/api/keys", {"name": "青龙"})
        self.assertEqual(code, 200, body)
        plain_key = body["item"]["key"]
        key_id = body["item"]["id"]

        # 独立 API 端：无 Key → 401
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "s", "text": "t"})
        self.assertEqual(code, 401)
        self.assertEqual(body["code"], "unauthorized")

        # 独立 API 端：管理接口不可见 → 404
        code, body = self.req(self.api_port, "GET", "/api/overview")
        self.assertEqual(code, 404)
        code, body = self.req(self.api_port, "POST", "/api/accounts", {"name": "x"})
        self.assertEqual(code, 404)

        # 独立 API 端：带 Key 发信（自动）
        hdr = {"X-API-Key": plain_key}
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "自动", "text": "t"}, hdr)
        self.assertEqual(code, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["account"]["email"], "a@163.com")

        # Bearer 头也可以
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "指定", "text": "t", "account": acc_id},
                              {"Authorization": "Bearer " + plain_key})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["mode"], "fixed")

        # 统计里 Key 有 2 次请求
        code, st = self.req(self.api_port, "GET", "/api/v1/stats", headers=hdr)
        self.assertEqual(code, 200)
        self.assertEqual(st["totals"]["requests"], 2)
        self.assertEqual(st["keys"][0]["requests"], 2)

        # 管理端 /api/v1/send 免 Key（飞牛登录态）
        code, body = self.req(self.admin_port, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "网关", "text": "t"})
        self.assertEqual(code, 200, body)

        # 管理端测试账号发送
        code, body = self.req(self.admin_port, "POST", f"/api/accounts/{acc_id}/test", {"to": "me@qq.com"})
        self.assertEqual(code, 200, body)
        self.assertEqual(FakeSMTP.sent[-1]["to"], ["me@qq.com"])

        # 日志查询
        code, body = self.req(self.admin_port, "GET", "/api/logs?limit=5")
        self.assertEqual(code, 200)
        self.assertEqual(len(body["logs"]), 4)

        # 表单方式提交也能发
        data = b"to=form%40qq.com&subject=form&text=hello"
        request = urllib.request.Request(f"http://127.0.0.1:{self.api_port}/api/v1/send", data=data, method="POST",
                                         headers={**hdr, "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(request, timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(body["ok"])

        # 删除 Key 后 401
        code, body = self.req(self.admin_port, "DELETE", f"/api/keys/{key_id}")
        self.assertEqual(code, 200)
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "s", "text": "t"}, hdr)
        self.assertEqual(code, 401)

        # 设置保存
        code, body = self.req(self.admin_port, "POST", "/api/settings", {"cooldown_minutes": 7, "max_attempts": 2})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["settings"]["cooldown_minutes"], 7)

        # 删除账号
        code, body = self.req(self.admin_port, "DELETE", f"/api/accounts/{acc_id}")
        self.assertEqual(code, 200)


class GatewayPrefixTests(unittest.TestCase):
    """飞牛统一网关无尾斜杠地址 /app/mail-gateway 下的 HTML base 注入与相对静态资源解析。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log_msgs = []
        log = mg.Logger("", echo=False)
        self.log = lambda msg, level="INFO": self.log_msgs.append((level, msg))
        self.gw = mg.Gateway(self.tmp.name, log)
        self.gw.settings.update({"API_ENABLED": "0"})
        self.srv = web._TCPServer(("127.0.0.1", 0), web.make_handler(self.gw, self.log, admin=True))
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        os.environ.pop("MAIL_GATEWAY_BASE_PATH", None)
        self.tmp.cleanup()

    def fetch(self, path):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers)

    def test_base_href_injected_and_assets_resolve(self):
        # 1. 网关无尾斜杠入口：注入 <base href="/app/mail-gateway/">，CSP 允许 base
        code, body, headers = self.fetch("/app/mail-gateway")
        self.assertEqual(code, 200)
        self.assertIn('<base href="/app/mail-gateway/">', body)
        self.assertIn("base-uri 'self'", headers.get("Content-Security-Policy", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-store")

        # 2. 相对路径资源在网关前缀下都能取到（浏览器按 base 解析后的真实请求路径）
        for asset in ("/app/mail-gateway/app.css", "/app/mail-gateway/app.js", "/app/mail-gateway/favicon.svg"):
            code, body, _h = self.fetch(asset)
            self.assertEqual(code, 200, asset)
            self.assertTrue(len(body) > 50, asset)
        # 带尾斜杠 / index.html 也一样
        code, body, _h = self.fetch("/app/mail-gateway/")
        self.assertIn('<base href="/app/mail-gateway/">', body)
        code, body, _h = self.fetch("/app/mail-gateway/index.html")
        self.assertIn('<base href="/app/mail-gateway/">', body)

        # 3. 本地预览（根路径）注入 <base href="/">
        code, body, _h = self.fetch("/")
        self.assertEqual(code, 200)
        self.assertIn('<base href="/">', body)

        # 4. 没注入 base 时浏览器会请求的错误路径 → 404 且写 WARN 日志，便于排查
        code, _body, _h = self.fetch("/app/app.css")
        self.assertEqual(code, 404)
        self.assertTrue(any(level == "WARN" and "Web 静态资源 404" in msg and "/app/app.css" in msg for level, msg in self.log_msgs), self.log_msgs)

        # 5. 启动脚本导出的 MAIL_GATEWAY_BASE_PATH 优先（即使网关把前缀剥掉、请求到达时是 /）
        os.environ["MAIL_GATEWAY_BASE_PATH"] = "/app/mail-gateway"
        code, body, _h = self.fetch("/")
        self.assertIn('<base href="/app/mail-gateway/">', body)
        self.assertNotIn('<base href="/">', body)


class RuntimeTests(unittest.TestCase):
    """真实监听端口的运行时行为：独立 API 端口热启停、脚本入口的异常映射。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = self.tmp.name
        self.log = mg.Logger("", echo=False)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.tmp.cleanup()

    def req(self, port, method, path, body=None, headers=None, timeout=5):
        url = f"http://127.0.0.1:{port}{path}"
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with self.opener.open(request, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw.strip().startswith("{") else raw)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_api_listener_lifecycle_and_hot_restart(self):
        gw = mg.Gateway(self.data_dir, self.log)
        p1 = free_port()
        gw.save_settings({"api_enabled": True, "api_bind": "127.0.0.1", "api_port": p1})
        servers = web.start_servers(gw, self.log, bind_sockets=False, api_tcp=True, tcp=False)
        try:
            self.assertTrue(gw.api_status["running"])
            self.assertEqual(gw.api_status["port"], p1)

            code, body = self.req(p1, "GET", "/api/health")
            self.assertEqual(code, 200)
            self.assertTrue(body["ok"])

            # 独立端口必须带 Key
            code, body = self.req(p1, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "s", "text": "t"})
            self.assertEqual(code, 401)
            self.assertEqual(body["code"], "unauthorized")

            key = gw.create_key({"name": "t"})["key"]
            # 带 Key 但没有账号 → 503 no_account（证明异常按 JSON 映射，而不是 500）
            code, body = self.req(p1, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "s", "text": "t"}, {"X-API-Key": key})
            self.assertEqual(code, 503)
            self.assertEqual(body["code"], "no_account")

            # 管理接口不在独立端口暴露
            code, body = self.req(p1, "GET", "/api/overview", headers={"X-API-Key": key})
            self.assertEqual(code, 404)

            # 保存设置后热改端口：新端口生效，旧端口关闭
            p2 = free_port()
            gw.save_settings({"api_port": p2})
            self.assertEqual(gw.api_status["port"], p2)
            code, body = self.req(p2, "GET", "/api/health")
            self.assertEqual(code, 200)
            with self.assertRaises(Exception):
                self.req(p1, "GET", "/api/health", timeout=2)

            # 关闭开关：端口停止监听
            gw.save_settings({"api_enabled": False})
            self.assertFalse(gw.api_status["running"])
            self.assertFalse(gw.api_status["enabled"])
            with self.assertRaises(Exception):
                self.req(p2, "GET", "/api/health", timeout=2)
        finally:
            servers.shutdown_all()

    def test_script_entry_maps_gateway_error(self):
        """以 `python mail_gateway.py --web` 启动时，业务异常要原样映射为 4xx/5xx JSON，而不是 500。"""
        script = os.path.join(ROOT, "vendor", "app", "mail_gateway.py")
        port = free_port()
        env = dict(os.environ)
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            env.pop(k, None)
        env["NO_PROXY"] = "127.0.0.1,localhost"
        proc = subprocess.Popen([sys.executable, "-W", "ignore", script, "--web", "--data-dir", self.data_dir,
                                 "--web-port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        try:
            ready = False
            for _ in range(60):
                try:
                    code, _body = self.req(port, "GET", "/api/health", timeout=1)
                    if code == 200:
                        ready = True
                        break
                except Exception:
                    time.sleep(0.15)
            self.assertTrue(ready, "预览服务未在预期时间内启动")

            # 不可达的 SMTP：账号测试应返回 502 send_failed（修复前因重复导入变成 500 internal_error）
            code, body = self.req(port, "POST", "/api/accounts", {
                "name": "本地测试", "email": "local@test.com", "password": "x", "smtp_host": "127.0.0.1",
                "smtp_port": 1, "security": "ssl", "daily_limit": 0,
            })
            self.assertEqual(code, 200, body)
            acc_id = body["item"]["id"]
            code, body = self.req(port, "POST", f"/api/accounts/{acc_id}/test", {"to": "me@qq.com"}, timeout=15)
            self.assertEqual(code, 502, body)
            self.assertEqual(body["code"], "send_failed")
            self.assertTrue(body.get("attempts"))

            # 管理端 /api/actions/send 同样返回 502（冷却已经生效 → 503 all_cooldown 也可接受，取决于冷却设置）
            code, body = self.req(port, "POST", "/api/actions/send", {"to": "me@qq.com", "subject": "s", "text": "t"}, timeout=15)
            self.assertIn(code, (502, 503), body)
            self.assertIn(body["code"], ("send_failed", "all_cooldown"))

            # 预览模式不启动独立 API 端口，且概览里明确标记为 preview
            code, ov = self.req(port, "GET", "/api/overview")
            self.assertEqual(code, 200)
            self.assertTrue(ov["api"].get("preview"))
            self.assertFalse(ov["api"]["running"])
            # 预览模式同样不启动 SMTP 收信端口
            self.assertTrue(ov["smtp"].get("preview"))
            self.assertFalse(ov["smtp"]["running"])
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


class AgentKeyTests(BaseCase):
    """给 Agent 的临时高权限 Key：生成 / 有效期 / 权限范围 / 吊销 / 统计。"""

    def test_create_defaults_and_hash_only(self):
        item = self.gw.create_agent_key({"name": "迁移脚本"})
        plain = item["key"]
        self.assertTrue(plain.startswith("mgk_"))
        self.assertEqual(item["name"], "迁移脚本")
        self.assertEqual(item["status"], "active")
        self.assertEqual(item["scopes"], mg.AGENT_SCOPE_IDS)  # 不传 scopes 默认全选
        self.assertEqual(item["expires_at"] - item["created_at"], 60 * 60)  # 默认 60 分钟
        self.assertNotIn("hash", item)
        stored = json.load(open(self.gw.agent_keys_path, encoding="utf-8"))["keys"][0]
        self.assertEqual(len(stored["hash"]), 64)
        self.assertNotEqual(stored["hash"], plain)
        self.assertNotIn(plain, json.dumps(stored))
        # 列表里不回传明文与哈希
        listed = self.gw.list_agent_keys()
        self.assertEqual(len(listed), 1)
        self.assertNotIn("hash", listed[0])
        self.assertNotIn("key", listed[0])
        self.assertEqual(listed[0]["prefix"], plain[:12] + "…")

    def test_validation(self):
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.create_agent_key({"scopes": []})
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(mg.GatewayError):
            self.gw.create_agent_key({"scopes": ["send", "root:all"]})
        with self.assertRaises(mg.GatewayError):
            self.gw.create_agent_key({"ttl_minutes": 0})
        with self.assertRaises(mg.GatewayError):
            self.gw.create_agent_key({"ttl_minutes": 1441})
        with self.assertRaises(mg.GatewayError):
            self.gw.create_agent_key({"ttl_minutes": "abc"})
        with self.assertRaises(mg.GatewayError):
            self.gw.create_agent_key({"name": "x" * 81})

    def test_scopes_normalized_and_ttl(self):
        item = self.gw.create_agent_key({"name": "只读", "ttl_minutes": 15, "scopes": ["logs:read", "accounts:read", "logs:read"]})
        self.assertEqual(item["scopes"], ["accounts:read", "logs:read"])  # 去重 + 按目录顺序
        self.assertEqual(item["expires_at"] - item["created_at"], 15 * 60)
        rec = self.gw.authenticate_agent_key(item["key"])
        self.assertEqual(rec["id"], item["id"])
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.require_agent_scope(rec, "send")
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(cm.exception.code, "forbidden")
        self.gw.require_agent_scope(rec, "logs:read")  # 不抛异常

    def test_authenticate_touch_and_rejections(self):
        item = self.gw.create_agent_key({"name": "agent"})
        rec = self.gw.authenticate_agent_key(item["key"], client="10.0.0.2")
        self.assertEqual(rec["requests"], 1)
        self.assertEqual(rec["last_used_at"] > 0, True)
        self.assertEqual(rec["last_client"], "10.0.0.2")
        rec2 = self.gw.authenticate_agent_key(item["key"], touch=False)
        self.assertEqual(rec2["requests"], 1)  # touch=False 不计数
        # 无效 / 空 / 拿 mgw_ 调用密钥来冒充
        for bad in ("", "mgk_wrong", self.gw.create_key({"name": "k"})["key"]):
            with self.assertRaises(mg.GatewayError) as cm:
                self.gw.authenticate_agent_key(bad)
            self.assertEqual(cm.exception.status, 401)
            self.assertEqual(cm.exception.code, "unauthorized")
        # 吊销 → agent_key_revoked；吊销幂等
        res = self.gw.revoke_agent_key(item["id"])
        self.assertEqual(res["item"]["status"], "revoked")
        self.assertGreater(res["item"]["revoked_at"], 0)
        again = self.gw.revoke_agent_key(item["id"])
        self.assertEqual(again["item"]["revoked_at"], res["item"]["revoked_at"])
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.authenticate_agent_key(item["key"])
        self.assertEqual(cm.exception.code, "agent_key_revoked")
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.revoke_agent_key("ak_missing")
        self.assertEqual(cm.exception.status, 404)

    def test_expired_key_rejected(self):
        item = self.gw.create_agent_key({"name": "过期", "ttl_minutes": 1})
        now = mg.now_ts()
        with self.gw._lock:
            self.gw._agent_keys[0]["expires_at"] = now - 5
            self.gw._save_agent_keys()
        listed = self.gw.list_agent_keys()[0]
        self.assertEqual(listed["status"], "expired")
        self.assertEqual(listed["remaining_seconds"], 0)
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.authenticate_agent_key(item["key"])
        self.assertEqual(cm.exception.status, 401)
        self.assertEqual(cm.exception.code, "agent_key_expired")

    def test_old_keys_pruned_on_create(self):
        old = self.gw.create_agent_key({"name": "old"})
        fresh = self.gw.create_agent_key({"name": "fresh"})
        long_ago = mg.now_ts() - (mg.AGENT_KEY_RETENTION_DAYS + 1) * 86400
        with self.gw._lock:
            for rec in self.gw._agent_keys:
                if rec["id"] == old["id"]:
                    rec["expires_at"] = long_ago
                    rec["revoked_at"] = long_ago
            self.gw._save_agent_keys()
        self.gw.create_agent_key({"name": "new"})
        ids = [k["id"] for k in self.gw.list_agent_keys()]
        self.assertNotIn(old["id"], ids)
        self.assertIn(fresh["id"], ids)

    def test_reload_from_disk(self):
        item = self.gw.create_agent_key({"name": "重启保留", "scopes": ["send"]})
        gw2 = mg.Gateway(self.data_dir)
        self.assertEqual(gw2.list_agent_keys()[0]["id"], item["id"])
        self.assertEqual(gw2.authenticate_agent_key(item["key"], touch=False)["scopes"], ["send"])

    def test_send_with_agent_key_records_ok_failed(self):
        self.add(name="A", email="a@163.com")
        item = self.gw.create_agent_key({"name": "发信 Agent", "scopes": ["send"]})
        rec = self.gw.authenticate_agent_key(item["key"])
        principal = {"kind": "agent", "id": rec["id"], "name": rec["name"]}
        res = self.gw.send({"to": "dest@qq.com", "subject": "s", "text": "t"}, api_key=principal)
        self.assertTrue(res["ok"])
        # 失败一次：SMTP 抛异常 → 502，且记到 agent key 的 failed 里
        FakeSMTP.fail_hosts = {"smtp.163.com": smtplib.SMTPServerDisconnected("boom")}
        with self.assertRaises(mg.GatewayError):
            self.gw.send({"to": "dest@qq.com", "subject": "s", "text": "t"}, api_key=principal)
        stored = json.load(open(self.gw.agent_keys_path, encoding="utf-8"))["keys"][0]
        self.assertEqual(stored["ok"], 1)
        self.assertEqual(stored["failed"], 1)
        self.assertEqual(stored["requests"], 1)  # 发信不重复计 requests（鉴权时已计）
        # 发送历史里标明是临时 Key 发的
        hist = self.gw.list_history(limit=5)
        self.assertEqual(hist[-1]["api_key"], {"id": rec["id"], "name": rec["name"], "kind": "agent"})
        # 账号统计里的 keys 表不会混入临时 Key
        self.assertNotIn(rec["id"], self.gw._stats["keys"])


class AgentApiTests(unittest.TestCase):
    """HTTP 层的临时高权限 API：管理侧生成/查看/吊销，Agent 侧 /api/agent/* 与权限校验。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = self.tmp.name
        FakeSMTP.sent = []
        FakeSMTP.fail_hosts = {}
        FakeSMTP.bad_auth = set()
        self._orig_ssl = mg.smtplib.SMTP_SSL
        self._orig_smtp = mg.smtplib.SMTP
        mg.smtplib.SMTP_SSL = FakeSMTP
        mg.smtplib.SMTP = FakeSMTP
        self.log = mg.Logger("", echo=False)
        self.gw = mg.Gateway(self.data_dir, self.log)
        self.gw.settings.update({"API_ENABLED": "0"})
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.admin_srv = web._TCPServer(("127.0.0.1", 0), web.make_handler(self.gw, self.log, admin=True))
        self.admin_port = self.admin_srv.server_address[1]
        threading.Thread(target=self.admin_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.api_srv = web._TCPServer(("127.0.0.1", 0), web.make_handler(self.gw, self.log, admin=False))
        self.api_port = self.api_srv.server_address[1]
        threading.Thread(target=self.api_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def tearDown(self):
        for srv in (self.admin_srv, self.api_srv):
            srv.shutdown()
            srv.server_close()
        mg.smtplib.SMTP_SSL = self._orig_ssl
        mg.smtplib.SMTP = self._orig_smtp
        self.tmp.cleanup()

    def req(self, port, method, path, body=None, headers=None):
        url = f"http://127.0.0.1:{port}{path}"
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with self.opener.open(request, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw.strip().startswith("{") else raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, json.loads(raw)

    def test_admin_create_list_revoke_and_agent_me(self):
        # 管理侧：目录 + 初始为空
        code, body = self.req(self.admin_port, "GET", "/api/agent-keys")
        self.assertEqual(code, 200, body)
        self.assertEqual(body["items"], [])
        self.assertEqual([s["id"] for s in body["scopes"]], mg.AGENT_SCOPE_IDS)
        self.assertEqual(body["default_ttl_minutes"], 60)
        self.assertEqual(body["max_ttl_minutes"], 1440)

        # 管理侧生成：明文只在这里出现一次
        code, body = self.req(self.admin_port, "POST", "/api/agent-keys", {"name": "给 Agent 调接口", "ttl_minutes": 30, "scopes": ["send", "logs:read"]})
        self.assertEqual(code, 200, body)
        item = body["item"]
        plain = item["key"]
        self.assertTrue(plain.startswith("mgk_"))
        self.assertEqual(item["scopes"], ["send", "logs:read"])
        self.assertEqual(item["expires_at"] - item["created_at"], 30 * 60)

        # 列表里没有明文/哈希
        code, body = self.req(self.admin_port, "GET", "/api/agent-keys")
        self.assertEqual(code, 200)
        self.assertEqual(len(body["items"]), 1)
        self.assertNotIn(plain, json.dumps(body))
        self.assertNotIn("hash", body["items"][0])
        self.assertNotIn("key", body["items"][0])

        # 独立 API 端口不暴露管理侧的 /api/agent-keys
        code, body = self.req(self.api_port, "GET", "/api/agent-keys")
        self.assertEqual(code, 404)
        code, body = self.req(self.api_port, "POST", "/api/agent-keys", {"name": "x"})
        self.assertEqual(code, 404)

        # Agent 侧：无 Key / 错 Key / 拿 mgw_ 调用密钥冒充 都 401
        code, body = self.req(self.api_port, "GET", "/api/agent/me")
        self.assertEqual(code, 401)
        code, body = self.req(self.api_port, "GET", "/api/agent/me", headers={"X-API-Key": "mgk_nope"})
        self.assertEqual(code, 401)
        mgw = self.req(self.admin_port, "POST", "/api/keys", {"name": "普通调用密钥"})[1]["item"]["key"]
        code, body = self.req(self.api_port, "GET", "/api/agent/me", headers={"X-API-Key": mgw})
        self.assertEqual(code, 401)
        self.assertIn("mgw_", body["error"])

        # /api/agent/me：独立端口（X-API-Key）与统一网关（Bearer）都可用
        code, body = self.req(self.api_port, "GET", "/api/agent/me", headers={"X-API-Key": plain})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["key"]["id"], item["id"])
        self.assertEqual(body["key"]["requests"], 1)
        code, body = self.req(self.admin_port, "GET", "/api/agent/me", headers={"Authorization": "Bearer " + plain})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["key"]["requests"], 2)

        # 吊销后立即 401 agent_key_revoked
        code, body = self.req(self.admin_port, "POST", f"/api/agent-keys/{item['id']}/revoke")
        self.assertEqual(code, 200, body)
        self.assertEqual(body["item"]["status"], "revoked")
        code, body = self.req(self.api_port, "GET", "/api/agent/me", headers={"X-API-Key": plain})
        self.assertEqual(code, 401)
        self.assertEqual(body["code"], "agent_key_revoked")

    def test_scope_enforcement_and_full_agent_flow(self):
        # 先建一个发件账号（管理侧）
        code, body = self.req(self.admin_port, "POST", "/api/accounts", {
            "name": "163 主号", "email": "a@163.com", "smtp_host": "smtp.163.com",
            "smtp_port": 465, "security": "ssl", "password": "code-a", "daily_limit": 10,
        })
        self.assertEqual(code, 200, body)
        acc_id = body["item"]["id"]

        # 只读临时 Key：只能看账号与日志，不能写、不能发信
        code, body = self.req(self.admin_port, "POST", "/api/agent-keys", {"name": "只读", "scopes": ["accounts:read", "logs:read"]})
        ro = body["item"]
        ro_hdr = {"X-API-Key": ro["key"]}
        code, body = self.req(self.api_port, "GET", "/api/agent/accounts", headers=ro_hdr)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["accounts"][0]["id"], acc_id)
        self.assertNotIn("code-a", json.dumps(body))
        code, body = self.req(self.api_port, "POST", "/api/agent/accounts", {"name": "x"}, ro_hdr)
        self.assertEqual(code, 403)
        self.assertEqual(body["code"], "forbidden")
        self.assertIn("accounts:write", body["error"])
        code, body = self.req(self.api_port, "GET", "/api/agent/keys", headers=ro_hdr)
        self.assertEqual(code, 403)
        code, body = self.req(self.api_port, "GET", "/api/agent/settings", headers=ro_hdr)
        self.assertEqual(code, 403)
        code, body = self.req(self.api_port, "POST", "/api/agent/send", {"to": "x@qq.com", "subject": "s", "text": "t"}, ro_hdr)
        self.assertEqual(code, 403)
        # /api/v1/send 用缺 send 权限的临时 Key → 403；/api/v1/accounts 有 accounts:read → 200；/api/v1/stats 有 logs:read → 200
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "s", "text": "t"}, ro_hdr)
        self.assertEqual(code, 403)
        code, body = self.req(self.api_port, "GET", "/api/v1/accounts", headers=ro_hdr)
        self.assertEqual(code, 200)
        code, body = self.req(self.api_port, "GET", "/api/v1/stats", headers=ro_hdr)
        self.assertEqual(code, 200)
        code, body = self.req(self.api_port, "GET", "/api/agent/logs?limit=5", headers=ro_hdr)
        self.assertEqual(code, 200)
        code, body = self.req(self.api_port, "GET", "/api/agent/stats", headers=ro_hdr)
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        # 只读 Key 不能碰管理侧的临时 Key 接口
        code, body = self.req(self.api_port, "POST", "/api/agent/agent-keys", {"name": "提权"}, ro_hdr)
        self.assertEqual(code, 404)

        # 全权限临时 Key：走一遍 Agent 的高权限操作
        code, body = self.req(self.admin_port, "POST", "/api/agent-keys", {"name": "全权限 Agent"})
        full = body["item"]
        full_hdr = {"Authorization": "Bearer " + full["key"]}
        self.assertEqual(full["scopes"], mg.AGENT_SCOPE_IDS)

        # 发信（/api/agent/send）
        code, body = self.req(self.api_port, "POST", "/api/agent/send", {"to": "dest@qq.com", "subject": "Agent 告警", "text": "磁盘 92%"}, full_hdr)
        self.assertEqual(code, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["account"]["email"], "a@163.com")
        self.assertEqual(FakeSMTP.sent[-1]["to"], ["dest@qq.com"])
        # 发信（/api/v1/send 也认 mgk_，需 send 权限）
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "dest@qq.com", "subject": "v1", "text": "t"}, full_hdr)
        self.assertEqual(code, 200, body)

        # 账号管理：新增 → 修改 → 测试发信 → 删除
        code, body = self.req(self.api_port, "POST", "/api/agent/accounts", {
            "name": "备用", "email": "b@163.com", "smtp_host": "smtp.163.com", "password": "code-b",
        }, full_hdr)
        self.assertEqual(code, 200, body)
        new_acc = body["item"]["id"]
        code, body = self.req(self.api_port, "POST", f"/api/agent/accounts/{new_acc}", {"name": "备用2", "daily_limit": 5}, full_hdr)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["item"]["name"], "备用2")
        code, body = self.req(self.api_port, "POST", f"/api/agent/accounts/{new_acc}/test", {"to": "me@qq.com"}, full_hdr)
        self.assertEqual(code, 200, body)
        code, body = self.req(self.api_port, "DELETE", f"/api/agent/accounts/{new_acc}", headers=full_hdr)
        self.assertEqual(code, 200, body)

        # 调用密钥管理：创建（明文一次）→ 列表 → 停用/启用 → 删除；且新建的 mgw_ 能正常发信
        code, body = self.req(self.api_port, "POST", "/api/agent/keys", {"name": "Agent 建的"}, full_hdr)
        self.assertEqual(code, 200, body)
        new_key = body["item"]
        code, body = self.req(self.api_port, "GET", "/api/agent/keys", headers=full_hdr)
        self.assertEqual(code, 200)
        self.assertNotIn(new_key["key"], json.dumps(body))
        code, body = self.req(self.api_port, "POST", f"/api/agent/keys/{new_key['id']}/toggle", {"enabled": False}, full_hdr)
        self.assertEqual(code, 200)
        self.assertFalse(body["item"]["enabled"])
        code, body = self.req(self.api_port, "POST", f"/api/agent/keys/{new_key['id']}/toggle", {"enabled": True}, full_hdr)
        self.assertTrue(body["item"]["enabled"])
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "x@qq.com", "subject": "mgw", "text": "t"}, {"X-API-Key": new_key["key"]})
        self.assertEqual(code, 200, body)
        code, body = self.req(self.api_port, "DELETE", f"/api/agent/keys/{new_key['id']}", headers=full_hdr)
        self.assertEqual(code, 200, body)

        # 日志 / 统计 / 设置
        code, body = self.req(self.api_port, "GET", "/api/agent/logs?limit=10&status=ok", headers=full_hdr)
        self.assertEqual(code, 200)
        self.assertGreaterEqual(len(body["logs"]), 3)
        self.assertTrue(all(r["status"] == "ok" for r in body["logs"]))
        code, body = self.req(self.api_port, "GET", "/api/agent/stats", headers=full_hdr)
        self.assertEqual(code, 200)
        self.assertEqual(body["totals"]["requests"], 4)  # agent/send + v1/send(mgk) + 账号测试发信 + v1/send(mgw)
        code, body = self.req(self.api_port, "GET", "/api/agent/settings", headers=full_hdr)
        self.assertEqual(code, 200)
        self.assertEqual(body["settings"]["api_port"], 18765)
        code, body = self.req(self.api_port, "POST", "/api/agent/settings", {"cooldown_minutes": 9, "max_attempts": 2}, full_hdr)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["settings"]["cooldown_minutes"], 9)
        self.assertEqual(body["settings"]["max_attempts"], 2)

        # 临时 Key 的统计：请求数 = 鉴权次数，成功/失败 = 发信结果
        listed = [k for k in self.req(self.admin_port, "GET", "/api/agent-keys")[1]["items"] if k["id"] == full["id"]][0]
        self.assertEqual(listed["ok"], 2)
        self.assertEqual(listed["failed"], 0)
        self.assertGreaterEqual(listed["requests"], 10)
        self.assertGreater(listed["last_used_at"], 0)

        # 过期：手工把有效期改到过去 → 401 agent_key_expired
        with self.gw._lock:
            for rec in self.gw._agent_keys:
                if rec["id"] == full["id"]:
                    rec["expires_at"] = mg.now_ts() - 1
            self.gw._save_agent_keys()
        code, body = self.req(self.api_port, "GET", "/api/agent/me", headers=full_hdr)
        self.assertEqual(code, 401)
        self.assertEqual(body["code"], "agent_key_expired")

    def test_session_api_admin_and_agent(self):
        self.req(self.admin_port, "POST", "/api/accounts", {
            "name": "163 主号", "email": "a@163.com", "smtp_host": "smtp.163.com", "password": "code-a",
        })
        # 管理侧（飞牛统一网关）新建 / 列出会话
        code, body = self.req(self.admin_port, "POST", "/api/sessions", {"name": "bettergi", "display_name": "BetterGI"})
        self.assertEqual(code, 200, body)
        sess = body["item"]
        self.assertTrue(sess["key"].startswith("mgw_"))
        code, body = self.req(self.admin_port, "GET", "/api/sessions")
        self.assertEqual(code, 200)
        self.assertEqual([s["id"] for s in body["sessions"]], [sess["id"]])
        # 独立 API 端口不暴露管理侧 /api/sessions
        code, body = self.req(self.api_port, "GET", "/api/sessions")
        self.assertEqual(code, 404)
        # 用会话密钥发信 → 统计/记录归到该会话
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "dest@qq.com", "subject": "会话发信", "text": "t"}, {"X-API-Key": sess["key"]})
        self.assertEqual(code, 200, body)
        code, body = self.req(self.admin_port, "GET", "/api/logs?session=" + sess["id"])
        self.assertEqual(code, 200)
        self.assertEqual(len(body["logs"]), 1)
        self.assertEqual(body["logs"][0]["session"]["name"], "bettergi")
        code, body = self.req(self.admin_port, "GET", "/api/sessions")
        self.assertEqual(body["sessions"][0]["stats"]["ok"], 1)

        # 只有 sessions:read 的临时 Key：能看会话（含密钥明文），不能改
        code, body = self.req(self.admin_port, "POST", "/api/agent-keys", {"name": "只读会话", "scopes": ["sessions:read", "logs:read"]})
        ro_hdr = {"X-API-Key": body["item"]["key"]}
        code, body = self.req(self.api_port, "GET", "/api/agent/sessions", headers=ro_hdr)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["sessions"][0]["key"], sess["key"])
        code, body = self.req(self.api_port, "POST", "/api/agent/sessions", {"name": "nope"}, ro_hdr)
        self.assertEqual(code, 403)
        self.assertIn("sessions:write", body["error"])
        code, body = self.req(self.api_port, "POST", f"/api/agent/sessions/{sess['id']}/rotate", {}, ro_hdr)
        self.assertEqual(code, 403)
        code, body = self.req(self.api_port, "GET", f"/api/agent/logs?session={sess['id']}", headers=ro_hdr)
        self.assertEqual(code, 200)
        self.assertEqual(len(body["logs"]), 1)

        # 全权限临时 Key：建会话 → 用返回的密钥发信 → 轮换（旧密钥 401）→ 停用 → 删除
        code, body = self.req(self.admin_port, "POST", "/api/agent-keys", {"name": "全权限"})
        full_hdr = {"Authorization": "Bearer " + body["item"]["key"]}
        code, body = self.req(self.api_port, "POST", "/api/agent/sessions", {"name": "epic-claimer", "display_name": "Epic 领取"}, full_hdr)
        self.assertEqual(code, 200, body)
        ep = body["item"]
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "dest@qq.com", "subject": "Epic", "text": "t"}, {"X-API-Key": ep["key"]})
        self.assertEqual(code, 200, body)
        code, body = self.req(self.api_port, "POST", f"/api/agent/sessions/{ep['id']}/rotate", {}, full_hdr)
        self.assertEqual(code, 200, body)
        self.assertNotEqual(body["item"]["key"], ep["key"])
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "dest@qq.com", "subject": "旧密钥", "text": "t"}, {"X-API-Key": ep["key"]})
        self.assertEqual(code, 401)
        new_key = self.req(self.api_port, "GET", "/api/agent/sessions", headers=full_hdr)[1]["sessions"]
        self.assertEqual(len(new_key), 2)
        ep_key = [s for s in new_key if s["id"] == ep["id"]][0]["key"]
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "dest@qq.com", "subject": "新密钥", "text": "t"}, {"X-API-Key": ep_key})
        self.assertEqual(code, 200, body)
        code, body = self.req(self.api_port, "POST", f"/api/agent/sessions/{ep['id']}/toggle", {"enabled": False}, full_hdr)
        self.assertEqual(code, 200, body)
        self.assertFalse(body["item"]["enabled"])
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "dest@qq.com", "subject": "停用", "text": "t"}, {"X-API-Key": ep_key})
        self.assertEqual(code, 401)
        code, body = self.req(self.api_port, "POST", f"/api/agent/sessions/{ep['id']}", {"display_name": "Epic 免费游戏", "enabled": True}, full_hdr)
        self.assertEqual(code, 200, body)
        self.assertEqual(body["item"]["display_name"], "Epic 免费游戏")
        code, body = self.req(self.api_port, "DELETE", f"/api/agent/sessions/{ep['id']}", headers=full_hdr)
        self.assertEqual(code, 200, body)
        code, body = self.req(self.api_port, "GET", "/api/agent/sessions", headers=full_hdr)
        self.assertEqual([s["name"] for s in body["sessions"]], ["bettergi"])
        # 管理侧轮换 + 删除
        code, body = self.req(self.admin_port, "POST", f"/api/sessions/{sess['id']}/rotate")
        self.assertEqual(code, 200, body)
        code, body = self.req(self.api_port, "POST", "/api/v1/send", {"to": "dest@qq.com", "subject": "旧", "text": "t"}, {"X-API-Key": sess["key"]})
        self.assertEqual(code, 401)
        code, body = self.req(self.admin_port, "DELETE", f"/api/sessions/{sess['id']}")
        self.assertEqual(code, 200, body)
        code, body = self.req(self.admin_port, "GET", "/api/sessions")
        self.assertEqual(body["sessions"], [])


class SessionTests(BaseCase):
    """会话（接入方）：每个会话一个专属 mgw_ 发信密钥，统计与发送记录按会话归属。"""

    def test_create_key_plaintext_and_verify(self):
        item = self.gw.create_session({"name": "bettergi", "display_name": "BetterGI", "remark": "每日委托检查"})
        self.assertTrue(item["id"].startswith("c_"))
        self.assertEqual(item["name"], "bettergi")
        self.assertEqual(item["display_name"], "BetterGI")
        self.assertEqual(item["remark"], "每日委托检查")
        self.assertEqual(item["key_id"], self.gw.verify_key(item["key"])["id"])
        self.assertTrue(item["key"].startswith("mgw_"))
        self.assertTrue(item["key_available"])
        self.assertTrue(item["enabled"])
        self.assertEqual(item["stats"], {"requests": 0, "ok": 0, "failed": 0, "today_ok": 0, "today_failed": 0, "last_used_at": 0})
        # 密钥文件只存哈希；会话文件才保存明文（仅管理员可见，用于复制）
        keys_raw = open(self.gw.keys_path, encoding="utf-8").read()
        self.assertNotIn(item["key"], keys_raw)
        self.assertIn("hash", json.loads(keys_raw)["keys"][0])
        self.assertIn(item["key"], open(self.gw.sessions_path, encoding="utf-8").read())
        # 列表返回同一把密钥，可随时复制
        listed = self.gw.list_sessions()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["key"], item["key"])

    def test_validation_and_duplicate(self):
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.create_session({"name": ""})
        self.assertEqual(cm.exception.status, 400)
        for bad in ("有 空格", "中文会话", "-dash", "a" * 41, "a/b"):
            with self.assertRaises(mg.GatewayError):
                self.gw.create_session({"name": bad})
        first = self.gw.create_session({"name": "epic-claimer"})
        self.assertEqual(first["display_name"], "epic-claimer")
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.create_session({"name": "epic-claimer"})
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(cm.exception.code, "session_exists")

    def test_toggle_rotate_rename_delete(self):
        self.add(name="163 主号", email="a@163.com")
        item = self.gw.create_session({"name": "douyin-spark", "display_name": "抖音续火花"})
        old_key = item["key"]
        sid = item["id"]
        # 发一封，统计记在会话上
        res = self.gw.send({"to": "dest@qq.com", "subject": "续火花", "text": "ok"}, api_key=self.gw.verify_key(old_key))
        self.assertEqual(res["account"]["email"], "a@163.com")
        st = self.gw.list_sessions()[0]["stats"]
        self.assertEqual((st["requests"], st["ok"], st["today_ok"], st["today_failed"]), (1, 1, 1, 0))
        self.assertGreater(st["last_used_at"], 0)

        # 停用：密钥立即失效；启用后恢复
        updated = self.gw.update_session(sid, {"enabled": False})
        self.assertFalse(updated["enabled"])
        self.assertIsNone(self.gw.verify_key(old_key))
        self.assertFalse(self.gw.list_keys()[0]["enabled"])
        updated = self.gw.update_session(sid, {"enabled": True})
        self.assertTrue(updated["enabled"])
        self.assertIsNotNone(self.gw.verify_key(old_key))

        # 改名 / 备注 / 标识
        updated = self.gw.update_session(sid, {"display_name": "抖音火花", "remark": "心跳", "name": "douyin-new"})
        self.assertEqual((updated["display_name"], updated["remark"], updated["name"]), ("抖音火花", "心跳", "douyin-new"))
        other = self.gw.create_session({"name": "taken"})
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.update_session(other["id"], {"name": "douyin-new"})
        self.assertEqual(cm.exception.status, 409)

        # 轮换：旧密钥立即失效，新密钥可用，统计与记录继续累计
        rotated = self.gw.rotate_session_key(sid)
        self.assertNotEqual(rotated["key"], old_key)
        self.assertIsNone(self.gw.verify_key(old_key))
        self.assertIsNotNone(self.gw.verify_key(rotated["key"]))
        self.assertEqual(rotated["id"], sid)
        self.assertEqual(rotated["stats"]["requests"], 1)
        res = self.gw.send({"to": "dest@qq.com", "subject": "轮换后", "text": "ok"}, api_key=self.gw.verify_key(rotated["key"]))
        self.assertEqual(res["account"]["email"], "a@163.com")
        self.assertEqual(self.gw.list_sessions()[0]["stats"]["requests"], 2)
        self.assertEqual(len(self.gw.list_history(session=sid)), 2)

        # 删除：会话与专属密钥一起删掉
        self.gw.delete_session(sid)
        self.assertIsNone(self.gw.verify_key(rotated["key"]))
        self.assertNotIn(sid, [s["id"] for s in self.gw.list_sessions()])
        with self.assertRaises(mg.GatewayError) as cm:
            self.gw.delete_session(sid)
        self.assertEqual(cm.exception.status, 404)

    def test_legacy_keys_migrated_to_sessions(self):
        legacy_plain = "mgw_" + "ab" * 16
        legacy = {
            "id": "k_aaaa1111", "name": "bettergi", "prefix": legacy_plain[:10] + "…",
            "hash": mg.hashlib.sha256(legacy_plain.encode("utf-8")).hexdigest(),
            "enabled": True, "created_at": 1700000000,
        }
        other = {
            "id": "k_bbbb2222", "name": "青龙通知", "prefix": "mgw_cccccccc…",
            "hash": mg.hashlib.sha256(b"mgw_other").hexdigest(), "enabled": False, "created_at": 1700000001,
        }
        mg.atomic_write_json(self.gw.keys_path, {"keys": [legacy, other]}, 0o600)
        gw2 = mg.Gateway(self.data_dir)
        sessions = gw2.list_sessions()
        self.assertEqual(len(sessions), 2)
        by_key = {s["key_id"]: s for s in sessions}
        self.assertEqual(by_key["k_aaaa1111"]["name"], "bettergi")
        self.assertEqual(by_key["k_aaaa1111"]["display_name"], "bettergi")
        self.assertEqual(by_key["k_aaaa1111"]["created_at"], 1700000000)
        # 旧密钥明文无法恢复，但继续有效
        self.assertEqual(by_key["k_aaaa1111"]["key"], "")
        self.assertFalse(by_key["k_aaaa1111"]["key_available"])
        self.assertEqual(gw2.verify_key(legacy_plain)["id"], "k_aaaa1111")
        # 中文名称无法当标识：回退成合法 slug，显示名保留中文；停用状态一起迁移
        self.assertEqual(by_key["k_bbbb2222"]["name"], "session")
        self.assertEqual(by_key["k_bbbb2222"]["display_name"], "青龙通知")
        self.assertFalse(by_key["k_bbbb2222"]["enabled"])
        # 再次启动不会重复迁移
        gw3 = mg.Gateway(self.data_dir)
        self.assertEqual(len(gw3.list_sessions()), 2)
        # 轮换迁移来的会话后即可拿到新明文，旧明文立即失效
        rotated = gw2.rotate_session_key(by_key["k_aaaa1111"]["id"])
        self.assertTrue(rotated["key_available"])
        self.assertTrue(rotated["key"].startswith("mgw_"))
        self.assertIsNone(gw2.verify_key(legacy_plain))
        self.assertEqual(gw2.verify_key(rotated["key"])["id"], "k_aaaa1111")

    def test_send_stats_and_history_filter_by_session(self):
        self.add(name="163 主号", email="a@163.com")
        a = self.gw.create_session({"name": "bettergi", "display_name": "BetterGI"})
        b = self.gw.create_session({"name": "clawhunt-vm", "display_name": "ClawHunt"})
        key_a = self.gw.verify_key(a["key"])
        key_b = self.gw.verify_key(b["key"])
        self.gw.send({"to": "dest@qq.com", "subject": "A1", "text": "t"}, api_key=key_a)
        self.gw.send({"to": "dest@qq.com", "subject": "A2", "text": "t"}, api_key=key_a)
        self.gw.send({"to": "dest@qq.com", "subject": "B1", "text": "t"}, api_key=key_b)
        # 失败也计入对应会话
        FakeSMTP.bad_auth = {"a@163.com"}
        with self.assertRaises(mg.GatewayError):
            self.gw.send({"to": "dest@qq.com", "subject": "B2", "text": "t"}, api_key=key_b)
        FakeSMTP.bad_auth = set()
        stats = {s["name"]: s["stats"] for s in self.gw.list_sessions()}
        self.assertEqual((stats["bettergi"]["requests"], stats["bettergi"]["ok"], stats["bettergi"]["today_ok"]), (2, 2, 2))
        self.assertEqual((stats["clawhunt-vm"]["requests"], stats["clawhunt-vm"]["ok"], stats["clawhunt-vm"]["failed"]), (2, 1, 1))
        self.assertEqual((stats["clawhunt-vm"]["today_ok"], stats["clawhunt-vm"]["today_failed"]), (1, 1))
        # 记录按会话筛选：ID 与标识都行，未知会话返回空
        logs_a = self.gw.list_history(session=a["id"])
        self.assertEqual([r["subject"] for r in logs_a], ["A2", "A1"])
        self.assertTrue(all(r["session"]["id"] == a["id"] and r["api_key"]["id"] == a["key_id"] for r in logs_a))
        self.assertEqual([r["subject"] for r in self.gw.list_history(session="clawhunt-vm")], ["B2", "B1"])
        self.assertEqual(self.gw.list_history(session="nope"), [])
        self.assertEqual(len(self.gw.list_history(limit=10)), 4)
        # 跨天后今日计数清零、累计保留
        self.gw._stats["day"] = "2000-01-01"
        stats = {s["name"]: s["stats"] for s in self.gw.list_sessions()}
        self.assertEqual((stats["bettergi"]["today_ok"], stats["bettergi"]["ok"]), (0, 2))
        # 概览也带会话
        ov = self.gw.overview()
        self.assertEqual(ov["summary"]["sessions"], 2)
        self.assertEqual(ov["summary"]["sessions_enabled"], 2)
        self.assertEqual(len(ov["sessions"]), 2)


def build_smtp_mail(subject="测试主题", html="<p>你好 <b>BetterGI</b></p>", text="你好 BetterGI",
                    from_addr="bettergi@local.test", from_name="原神小助手", attachment=b"\xff\xd8\xff\xe0demo-jpeg-bytes",
                    to="owner@qq.com"):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{from_name} <{from_addr}>" if from_name else from_addr
    msg["To"] = to
    if text:
        msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    if attachment:
        msg.add_attachment(attachment, maintype="image", subtype="jpeg", filename="screenshot.jpg")
    return msg


class SmtpInboundTests(unittest.TestCase):
    """「邮箱式」SMTP 收信（原生 BetterGI 等只支持 SMTP 发信的工具直接填本服务当邮箱用）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = self.tmp.name
        FakeSMTP.sent = []
        FakeSMTP.fail_hosts = {}
        FakeSMTP.bad_auth = set()
        self._orig_ssl = mg.smtplib.SMTP_SSL
        self._orig_smtp = mg.smtplib.SMTP
        mg.smtplib.SMTP_SSL = FakeSMTP
        mg.smtplib.SMTP = FakeSMTP
        self.log = mg.Logger("", echo=False)
        self.gw = mg.Gateway(self.data_dir, self.log)
        self.smtp_port = free_port()
        self.gw.settings.update({"SMTP_ENABLED": "1", "SMTP_BIND": "127.0.0.1", "SMTP_PORT": str(self.smtp_port)})
        self.servers = web.start_servers(self.gw, self.log, bind_sockets=False, api_tcp=False, smtp_tcp=True, tcp=False)
        self.assertTrue(self.gw.smtp_status["running"], self.gw.smtp_status)
        self.assertEqual(self.gw.smtp_status["port"], self.smtp_port)

    def tearDown(self):
        self.servers.shutdown_all()
        mg.smtplib.SMTP_SSL = self._orig_ssl
        mg.smtplib.SMTP = self._orig_smtp
        self.tmp.cleanup()

    def add_account(self, name="163 主号", email="a@163.com", **kw):
        payload = {"name": name, "email": email, "smtp_host": "smtp." + email.split("@")[1], "password": "code"}
        payload.update(kw)
        return self.gw.add_account(payload)

    def raw_session(self):
        sock = socket.create_connection(("127.0.0.1", self.smtp_port), timeout=5)
        rfile = sock.makefile("rb")

        def read():
            line = rfile.readline().decode("utf-8", "replace").rstrip("\r\n")
            return line

        def send(line):
            sock.sendall((line + "\r\n").encode("utf-8"))

        return sock, read, send

    def test_settings_defaults_validation_and_conflict(self):
        view = self.gw.settings_view()
        self.assertTrue(view["smtp_enabled"])
        self.assertEqual(view["smtp_bind"], "127.0.0.1")
        self.assertEqual(view["smtp_port"], self.smtp_port)
        # 未配置时的默认值：2525 / 0.0.0.0
        self.assertEqual(mg.SETTINGS_DEFAULTS["SMTP_PORT"], "2525")
        self.assertEqual(mg.SETTINGS_DEFAULTS["SMTP_BIND"], "0.0.0.0")
        self.assertEqual(mg.DEFAULT_SMTP_IN_PORT, 2525)
        saved = self.gw.save_settings({"smtp_port": 2526, "smtp_bind": "0.0.0.0"})
        self.assertEqual(saved["smtp_port"], 2526)
        with self.assertRaises(mg.GatewayError) as ctx:
            self.gw.save_settings({"smtp_port": 80})
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(mg.GatewayError):
            self.gw.save_settings({"smtp_bind": "bad host!"})
        # 与发信 API 端口冲突：两者都启用且端口相同 → 400
        with self.assertRaises(mg.GatewayError) as ctx:
            self.gw.save_settings({"api_port": 2526})
        self.assertEqual(ctx.exception.code, "bad_request")
        self.assertIn("SMTP", ctx.exception.message)
        # SMTP 关掉后不冲突
        saved = self.gw.save_settings({"smtp_enabled": False, "api_port": 2526})
        self.assertFalse(saved["smtp_enabled"])
        # 写回 env 文件里也有 SMTP 配置项
        with open(os.path.join(self.data_dir, "mail-gateway.env"), "r", encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("SMTP_ENABLED=0", text)
        self.assertIn("SMTP_PORT=2526", text)
        self.assertIn("SMTP_BIND=0.0.0.0", text)

    def test_authenticate_smtp_variants(self):
        sess = self.gw.create_session({"name": "bettergi", "display_name": "BetterGI"})
        key = sess["key"]
        self.assertEqual(self.gw.authenticate_smtp("bettergi", key)["session"]["id"], sess["id"])
        self.assertEqual(self.gw.authenticate_smtp("BetterGI", key)["session"]["id"], sess["id"])
        self.assertEqual(self.gw.authenticate_smtp(sess["id"], key)["session"]["id"], sess["id"])
        self.assertEqual(self.gw.authenticate_smtp("bettergi@mgw.local", key)["session"]["id"], sess["id"])
        self.assertEqual(self.gw.authenticate_smtp("", key)["session"]["id"], sess["id"])
        # 用户名位置直接填密钥 / 用户名与密码填反
        self.assertEqual(self.gw.authenticate_smtp(key, "")["session"]["id"], sess["id"])
        self.assertEqual(self.gw.authenticate_smtp(key, "bettergi")["session"]["id"], sess["id"])
        # 用户名不匹配 / 密码错 / 空
        self.assertIsNone(self.gw.authenticate_smtp("other", key))
        self.assertIsNone(self.gw.authenticate_smtp("bettergi", "mgw_wrong"))
        self.assertIsNone(self.gw.authenticate_smtp("bettergi", "code"))
        self.assertIsNone(self.gw.authenticate_smtp("", ""))
        # 临时高权限 mgk_ 不能当 SMTP 密码
        ak = self.gw.create_agent_key({"name": "agent", "ttl_minutes": 30})
        self.assertIsNone(self.gw.authenticate_smtp("bettergi", ak["key"]))
        # 停用会话 → 拒绝；轮换后旧密钥失效、新密钥可用
        self.gw.update_session(sess["id"], {"enabled": False})
        self.assertIsNone(self.gw.authenticate_smtp("bettergi", key))
        self.gw.update_session(sess["id"], {"enabled": True})
        self.assertIsNotNone(self.gw.authenticate_smtp("bettergi", key))
        rotated = self.gw.rotate_session_key(sess["id"])
        self.assertIsNone(self.gw.authenticate_smtp("bettergi", key))
        self.assertIsNotNone(self.gw.authenticate_smtp("bettergi", rotated["key"]))

    def test_protocol_ehlo_auth_login_and_errors(self):
        sess = self.gw.create_session({"name": "bettergi", "display_name": "BetterGI"})
        key = sess["key"]
        # EHLO：通告 AUTH PLAIN LOGIN / SIZE / 8BITMIME，不通告 STARTTLS（BetterGI 才会明文继续）
        sock, read, send = self.raw_session()
        try:
            self.assertTrue(read().startswith("220 "))
            send("EHLO bettergi.local")
            lines = []
            while True:
                line = read()
                lines.append(line)
                if line.startswith("250 "):
                    break
            joined = "\n".join(lines)
            self.assertIn("250-AUTH PLAIN LOGIN", joined)
            self.assertIn("250-SIZE ", joined)
            self.assertIn("250-8BITMIME", joined)
            self.assertNotIn("STARTTLS", joined)
            # STARTTLS 明确不支持
            send("STARTTLS")
            self.assertTrue(read().startswith("502 "))
            # 未认证不能 MAIL FROM
            send("MAIL FROM:<bettergi@local.test>")
            self.assertTrue(read().startswith("530 "))
            # AUTH LOGIN 两步挑战
            send("AUTH LOGIN")
            self.assertEqual(read(), "334 VXNlcm5hbWU6")
            send(base64.b64encode(b"bettergi").decode())
            self.assertEqual(read(), "334 UGFzc3dvcmQ6")
            send(base64.b64encode(key.encode()).decode())
            self.assertTrue(read().startswith("235 "))
            # 已认证后再 AUTH → 503
            send("AUTH PLAIN " + base64.b64encode(b"\x00bettergi\x00" + key.encode()).decode())
            self.assertTrue(read().startswith("503 "))
            # RCPT 地址非法 → 550
            send("MAIL FROM:<bettergi@local.test>")
            self.assertTrue(read().startswith("250 "))
            send("RCPT TO:<not-an-email>")
            self.assertTrue(read().startswith("550 "))
            send("RCPT TO:<owner@qq.com>")
            self.assertTrue(read().startswith("250 "))
            send("QUIT")
            self.assertTrue(read().startswith("221 "))
        finally:
            sock.close()

        # smtplib：错误密码 / 未知用户 / 停用会话 → 535
        def try_login(user, pwd):
            with REAL_SMTP("127.0.0.1", self.smtp_port, timeout=5) as s:
                s.ehlo("bettergi.local")
                s.login(user, pwd)

        with self.assertRaises(smtplib.SMTPAuthenticationError) as ctx:
            try_login("bettergi", "mgw_wrong_password_value")
        self.assertEqual(ctx.exception.smtp_code, 535)
        with self.assertRaises(smtplib.SMTPAuthenticationError):
            try_login("someone-else", key)
        self.gw.update_session(sess["id"], {"enabled": False})
        with self.assertRaises(smtplib.SMTPAuthenticationError):
            try_login("bettergi", key)
        self.gw.update_session(sess["id"], {"enabled": True})
        try_login("bettergi", key)

        # 未认证直接 sendmail → MAIL FROM 被拒 530
        with REAL_SMTP("127.0.0.1", self.smtp_port, timeout=5) as s:
            s.ehlo("bettergi.local")
            with self.assertRaises(smtplib.SMTPSenderRefused) as ctx:
                s.sendmail("bettergi@local.test", ["owner@qq.com"], build_smtp_mail().as_bytes())
            self.assertEqual(ctx.exception.smtp_code, 530)

    def test_delivery_auto_balance_fixed_and_stats(self):
        self.add_account("163 主号", "a@163.com", daily_limit=0)
        self.add_account("139 备用", "b@139.com", daily_limit=0)
        sess = self.gw.create_session({"name": "bettergi", "display_name": "BetterGI"})
        key = sess["key"]

        def deliver(msg, user="bettergi", pwd=None, from_addr=None, to_addrs=None):
            with REAL_SMTP("127.0.0.1", self.smtp_port, timeout=10) as s:
                s.ehlo("bettergi.local")
                s.login(user, key if pwd is None else pwd)
                return s.sendmail(from_addr or "bettergi@local.test", to_addrs or ["owner@qq.com"], msg.as_bytes())

        # 1) 自动均衡：两封交替走 a / b；HTML + 附件（BetterGI 的截图）都要转发出去
        mail = build_smtp_mail()
        deliver(mail)
        deliver(build_smtp_mail(subject="第二封", attachment=None))
        self.assertEqual([x["host"] for x in FakeSMTP.sent], ["smtp.163.com", "smtp.139.com"])
        sent0 = FakeSMTP.sent[0]
        self.assertEqual(sent0["from"], "a@163.com")
        self.assertEqual(sent0["to"], ["owner@qq.com"])
        fwd = sent0["msg"]
        self.assertEqual(fwd["Subject"], "测试主题")
        self.assertIn("a@163.com", fwd["From"])
        self.assertIn("原神小助手", fwd["From"])
        self.assertEqual(fwd["To"], "owner@qq.com")
        html_body = fwd.get_body(preferencelist=("html",)).get_content()
        self.assertIn("BetterGI", html_body)
        self.assertIn("你好 BetterGI", fwd.get_body(preferencelist=("plain",)).get_content())
        atts = list(fwd.iter_attachments())
        self.assertEqual([a.get_filename() for a in atts], ["screenshot.jpg"])
        self.assertEqual(atts[0].get_content(), b"\xff\xd8\xff\xe0demo-jpeg-bytes")

        # 2) From 正好是已配置账号邮箱 → 指定该账号（即使自动轮询下一轮是 a）
        deliver(build_smtp_mail(subject="指定账号", from_addr="b@139.com", from_name="备用"), from_addr="b@139.com")
        self.assertEqual(FakeSMTP.sent[-1]["host"], "smtp.139.com")
        rec_fixed = self.gw.list_history(limit=1)[0]
        self.assertEqual((rec_fixed["mode"], rec_fixed["account_email"]), ("fixed", "b@139.com"))
        self.assertEqual(rec_fixed["source"], "smtp")

        # 3) 记录与统计归到会话
        logs = self.gw.list_history(session=sess["id"])
        self.assertEqual(len(logs), 3)
        self.assertTrue(all(r["source"] == "smtp" and r["session"]["id"] == sess["id"] and r["api_key"]["id"] == sess["key_id"] for r in logs))
        self.assertEqual({r["mode"] for r in logs}, {"auto", "fixed"})
        st = self.gw.list_sessions()[0]["stats"]
        self.assertEqual((st["requests"], st["ok"], st["failed"], st["today_ok"], st["today_failed"]), (3, 3, 0, 3, 0))
        # 按会话筛选也能筛到
        self.assertEqual(len(self.gw.list_history(session="bettergi")), 3)

        # 4) 上游发信失败 → SMTP 返回 4xx，会话记失败并留记录
        FakeSMTP.bad_auth = {"a@163.com", "b@139.com"}
        with self.assertRaises(smtplib.SMTPDataError) as ctx:
            deliver(build_smtp_mail(subject="会失败"))
        self.assertTrue(400 <= ctx.exception.smtp_code < 500, ctx.exception)
        st = self.gw.list_sessions()[0]["stats"]
        self.assertEqual((st["requests"], st["ok"], st["failed"], st["today_failed"]), (4, 3, 1, 1))
        rec = self.gw.list_history(limit=1)[0]
        self.assertFalse(rec["ok"])
        self.assertEqual(rec["source"], "smtp")
        self.assertEqual(rec["session"]["name"], "bettergi")

        # 5) 没有任何正文的邮件 → 554 永久失败
        FakeSMTP.bad_auth = set()
        empty = EmailMessage()
        empty["Subject"] = "空邮件"
        empty["From"] = "bettergi@local.test"
        empty["To"] = "owner@qq.com"
        raw_empty = b"Subject: Empty\r\nFrom: bettergi@local.test\r\nTo: owner@qq.com\r\n\r\n"
        with REAL_SMTP("127.0.0.1", self.smtp_port, timeout=5) as s:
            s.ehlo("bettergi.local")
            s.login("bettergi", key)
            with self.assertRaises(smtplib.SMTPDataError) as ctx:
                s.sendmail("bettergi@local.test", ["owner@qq.com"], raw_empty)
            self.assertEqual(ctx.exception.smtp_code, 554)
        self.assertEqual(len(self.gw.list_history(limit=10)), 4)  # 554 不产生发送记录

    def test_listener_hot_restart_disable_and_overview(self):
        ov = self.gw.overview()
        self.assertTrue(ov["smtp"]["running"])
        self.assertEqual(ov["smtp"]["port"], self.smtp_port)
        self.assertTrue(ov["smtp"]["enabled"])

        # 改端口 → 热重启：新端口能连上并收到 220，旧端口关闭
        p2 = free_port()
        self.gw.save_settings({"smtp_port": p2})
        self.assertEqual(self.gw.smtp_status["port"], p2)
        with REAL_SMTP("127.0.0.1", p2, timeout=5) as s:
            self.assertEqual(s.noop()[0], 250)
        with self.assertRaises(Exception):
            socket.create_connection(("127.0.0.1", self.smtp_port), timeout=1).close()

        # 关闭开关 → 停止监听，状态明确为未开启
        self.gw.save_settings({"smtp_enabled": False})
        self.assertFalse(self.gw.smtp_status["running"])
        self.assertFalse(self.gw.smtp_status["enabled"])
        with self.assertRaises(Exception):
            socket.create_connection(("127.0.0.1", p2), timeout=1).close()

        # 再打开 → 恢复监听
        self.gw.save_settings({"smtp_enabled": True, "smtp_port": p2})
        self.assertTrue(self.gw.smtp_status["running"])
        with REAL_SMTP("127.0.0.1", p2, timeout=5) as s:
            self.assertEqual(s.noop()[0], 250)

    def test_admin_settings_payload_includes_smtp(self):
        self.gw.settings.update({"API_ENABLED": "0"})
        admin_srv = web._TCPServer(("127.0.0.1", 0), web.make_handler(self.gw, self.log, admin=True))
        port = admin_srv.server_address[1]
        threading.Thread(target=admin_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def req(method, path, body=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                             headers={"Content-Type": "application/json"} if data is not None else {})
            with opener.open(request, timeout=5) as resp:
                return json.loads(resp.read().decode("utf-8"))

        try:
            body = req("GET", "/api/settings")
            self.assertEqual(body["settings"]["smtp_port"], self.smtp_port)
            self.assertTrue(body["smtp"]["running"])
            new_port = free_port()
            body = req("POST", "/api/settings", {"smtp_port": new_port})
            self.assertEqual(body["settings"]["smtp_port"], new_port)
            self.assertEqual(body["smtp"]["port"], new_port)
            self.assertTrue(body["smtp"]["running"])
            ov = req("GET", "/api/overview")
            self.assertEqual(ov["smtp"]["port"], new_port)
            self.assertTrue(ov["smtp"]["running"])
        finally:
            admin_srv.shutdown()
            admin_srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)