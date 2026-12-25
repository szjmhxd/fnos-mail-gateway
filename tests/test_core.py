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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "vendor", "app"))

import mail_gateway as mg  # noqa: E402
import mail_gateway_web as web  # noqa: E402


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
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    unittest.main(verbosity=2)