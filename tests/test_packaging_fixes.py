"""v1.3.3 打包/桌面壳/性能修复回归测试。

覆盖：静态资源 ETag/gzip/304 与首页 no-store、一次性引导码
换会话（单次使用）、vendor 检测不再要求 frontend（便携包只带
DeerFlow 后端）、schema 版本检测与迁移前自动备份、打包脚本
固定版本+哈希与瘦身清单、桌面壳秘密/Job Object/PID 身份/
端口切换逻辑存在性。
运行：python3 -m unittest tests.test_packaging_fixes -v
"""
import gzip
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import server  # noqa: E402
from app.store import SCHEMA_VERSION, Store  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent


def load_build_module():
    spec = importlib.util.spec_from_file_location(
        "build_portable", PROJECT / "packaging" / "build_portable.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class HttpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        vendor = self.root / "vendor" / "deer-flow"
        (vendor / "backend").mkdir(parents=True)
        (vendor / "config.example.yaml").write_text("sandbox: {}\n")
        (vendor / "LICENSE").write_text("MIT\n")
        self.store = Store(self.root / "data")
        env = {"MLA_BOOT_SECRET": "test-secret-0123456789",
               "MLA_BOOTSTRAP_CODE": "test-code-0123456789"}
        with mock.patch.dict(os.environ, env):
            self.app = server.App(store=self.store,
                                  project_root=self.root,
                                  static_dir=PROJECT / "static")
        self.httpd = server.make_server(port=0, app=self.app)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.shutdown)

    def raw(self, path, headers=None, follow=True):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", headers=headers or {})
        opener = urllib.request.build_opener()
        if not follow:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *a, **k):
                    return None
            opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(req, timeout=5) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()


class TestStaticCache(HttpCase):
    def test_etag_gzip_304(self):
        code, headers, body = self.raw(
            "/static/app.js", {"Accept-Encoding": "gzip"})
        self.assertEqual(code, 200)
        etag = headers.get("ETag")
        self.assertTrue(etag)
        self.assertEqual(headers.get("Content-Encoding"), "gzip")
        self.assertIn("no-cache", headers.get("Cache-Control") or "")
        self.assertTrue(gzip.decompress(body))
        code, headers, body = self.raw(
            "/static/app.js", {"If-None-Match": etag})
        self.assertEqual(code, 304)
        self.assertEqual(body, b"")

    def test_index_no_store_and_no_token_when_anonymous(self):
        code, headers, body = self.raw("/")
        self.assertEqual(code, 200)
        self.assertIn("no-store", headers.get("Cache-Control") or "")
        self.assertNotRegex(body.decode(),
                            r'name="mla-token" content="[^"]+"')


class TestBootstrap(HttpCase):
    def test_bootstrap_single_use(self):
        code, headers, _ = self.raw(
            "/api/auth/bootstrap?code=test-code-0123456789",
            follow=False)
        self.assertEqual(code, 302)
        cookie = headers.get("Set-Cookie") or ""
        self.assertIn("mla_session=", cookie)
        self.assertIn("HttpOnly", cookie)
        # 复用同一引导码必须拒绝
        code, _, _ = self.raw(
            "/api/auth/bootstrap?code=test-code-0123456789",
            follow=False)
        self.assertEqual(code, 403)
        # 错误码拒绝
        code, _, _ = self.raw("/api/auth/bootstrap?code=wrong",
                              follow=False)
        self.assertEqual(code, 403)
        # 带会话 cookie 首页注入令牌
        session = cookie.split(";")[0]
        code, _, body = self.raw("/", {"Cookie": session})
        self.assertEqual(code, 200)
        self.assertRegex(body.decode(),
                         r'name="mla-token" content="[^"]+"')


class TestVendorSlimStatus(HttpCase):
    def test_vendor_ok_without_frontend(self):
        status = server.vendor_status(self.root)
        self.assertTrue(status["ok"], status)
        self.assertNotIn("frontend", status["checks"])


class TestSchemaBackup(unittest.TestCase):
    def test_migration_backup_and_version(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "data"
            store = Store(root)
            self.assertIsNone(store.schema_backup)  # 新装不备份
            conn = sqlite3.connect(root / "global.db")
            self.assertEqual(
                conn.execute("PRAGMA user_version").fetchone()[0],
                SCHEMA_VERSION)
            conn.execute("PRAGMA user_version=0")  # 模拟旧版库
            conn.commit()
            conn.close()
            store2 = Store(root)
            self.assertTrue(store2.schema_backup)
            backup_db = Path(store2.schema_backup) / "global.db"
            self.assertTrue(backup_db.is_file())
            # 已是当前版本，再启动不重复备份
            store3 = Store(root)
            self.assertIsNone(store3.schema_backup)


class TestBuildScriptPins(unittest.TestCase):
    def test_pinned_versions_and_hashes(self):
        bp = load_build_module()
        self.assertRegex(bp.PYTHON_EMBED_SHA256, r"^[0-9a-f]{64}$")
        self.assertRegex(bp.PIP_WHEEL_SHA256, r"^[0-9a-f]{64}$")
        self.assertIn("python.org", bp.PYTHON_EMBED_URL)
        self.assertIn(bp.PYTHON_VERSION, bp.PYTHON_EMBED_URL)
        self.assertTrue(bp.GOVERSIONINFO_VERSION.startswith("v"))
        self.assertLessEqual(bp.PORTABLE_MAX_BYTES, 32 * 1024 * 1024)
        # 瘦身清单不得包含前端/demo/docs
        joined = " ".join(bp.VENDOR_KEEP_DIRS + bp.VENDOR_KEEP_FILES)
        for banned in ("frontend", "demo", "CHANGELOG", "deploy"):
            self.assertNotIn(banned, joined)
        self.assertIn("LICENSE", bp.VENDOR_KEEP_FILES)
        usage = bp.usage_text()
        self.assertIn("不关窗口热升级", usage)
        self.assertIn("需重启一次", usage)
        self.assertIn("准备DeerFlow执行环境.bat", usage)

    def test_launcher_hardening_markers(self):
        main_go = (PROJECT / "packaging/launcher/main.go").read_text(
            encoding="utf-8")
        for needle in ("MLA_BOOT_SECRET", "MLA_BOOTSTRAP_CODE",
                       "CreateJobObjectW", "KILL_ON_JOB_CLOSE",
                       "QueryFullProcessImageNameW", "GetProcessTimes",
                       "exchangeSession", "probeVersion",
                       "edgeAppFallback", "crypto/rand"):
            self.assertIn(needle, main_go)


if __name__ == "__main__":
    unittest.main()
