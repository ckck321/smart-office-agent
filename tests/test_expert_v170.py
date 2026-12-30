import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
import urllib.request
import zipfile
import zlib
from pathlib import Path
from unittest import mock

from app import capabilities, deerflow_adapter, integrations, knowledge
from app import model_pool as mp
from app import updater
from app.errors import ValidationError
from app.version import VERSION

ROOT = Path(__file__).resolve().parent.parent


def entry(root, name, kind, model, priority, **kw):
    body = {"name": name, "kind": kind,
            "base_url": f"https://{name}.example/v1", "model": model,
            "api_key": "key-" + name + "-123456", "priority": priority}
    body.update(kw)
    return mp.save_entry(root, body)


class KnowledgeV170Test(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_indexes_and_sql_filter_beyond_limit(self):
        for i in range(5):
            knowledge.import_bytes(
                self.root, f"doc{i}.txt", f"内容{i} 共同词".encode(),
                category="甲类" if i else "乙类")
        out = knowledge.list_docs(self.root, category="乙类", limit=1)
        self.assertEqual([d["category"] for d in out["docs"]], ["乙类"])
        self.assertEqual(out["stats"]["docs"], 5)
        db = knowledge.knowledge_dir(self.root) / "knowledge.db"
        conn = sqlite3.connect(db)
        idx = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        conn.close()
        self.assertTrue({"idx_chunks_doc", "idx_docs_category",
                         "idx_docs_status", "idx_docs_sha"} <= idx)

    def test_stats_cache_and_like_escape(self):
        knowledge.import_bytes(self.root, "100%_x.txt", b"hello",
                               category="c")
        out = knowledge.list_docs(self.root, q="100%_")
        self.assertEqual(len(out["docs"]), 1)
        again = knowledge.list_docs(self.root)
        self.assertEqual(again["stats"]["docs"], 1)

    def test_pdf_fallback_bounded_extract(self):
        stream = zlib.compress(b"BT (Hello PDF) Tj ET")
        pdf = (b"%PDF-1.4\n1 0 obj<</Length " + str(len(stream)).encode()
               + b">>stream\n" + stream + b"\nendstream endobj %%EOF")
        with mock.patch.dict("sys.modules", {"pypdf": None}):
            text = knowledge._extract_pdf(pdf)
        self.assertIn("Hello PDF", text)
        self.assertEqual(knowledge._extract_pdf(b"stream" + b"x" * 100), "")

    def test_ocr_isolated_env_path(self):
        env = self.root / "capability_env" / "rapidocr"
        pkg = env / "rapidocr_onnxruntime"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text(
            "class RapidOCR:\n"
            "    def __call__(self, path):\n"
            "        return [[None, '识别文字']], None\n")
        self.assertTrue(knowledge.ocr_available(self.root))
        text, note = knowledge._extract_image(
            self.root / "x.png", data_root=self.root)
        self.assertEqual(text, "识别文字")
        self.assertEqual(note, "")


class ModelPoolV170Test(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_non_chat_filter_and_qwen_omni_kept(self):
        for model in ("MinerU2.5", "OmniVoice", "PaddleOCR-VL",
                      "bge-m3", "kling-video"):
            self.assertFalse(mp._chat_capable(model), model)
        self.assertTrue(mp._chat_capable("Qwen3-Omni-30B"))
        entry(self.root, "free", "free", "MinerU2.5", 1)
        entry(self.root, "main", "main", "deepseek-chat", 999)
        plan = mp.dispatch_plan(self.root, text="写一份报告")
        self.assertNotIn("MinerU2.5",
                         [a["model"] for a in plan["attempts"]])
        self.assertTrue(any("非对话" in s["reason"]
                            for s in plan["skipped"]))

    def test_free_hard_tier_before_strong_main(self):
        entry(self.root, "main", "main", "gpt-5-pro", 1)
        entry(self.root, "backup", "backup", "gpt-5", 2)
        entry(self.root, "free", "free", "qwen-flash", 999)
        plan = mp.dispatch_plan(
            self.root, text="深度分析复杂架构并全面评估多步骤方案")
        kinds = [a["kind"] for a in plan["attempts"]]
        self.assertEqual(kinds, sorted(
            kinds, key={"free": 0, "backup": 1, "main": 2}.get))

    def test_cost_accounting_free_zero_and_unknown(self):
        entry(self.root, "main", "main", "m", 999,
              price_input_cny_per_m=2, price_output_cny_per_m=8)
        entry(self.root, "free", "free", "f", 1)

        def transport(e, payload):
            return 200, {"choices": [{"message": {"content": "ok"}}],
                         "usage": {"prompt_tokens": 1000000,
                                   "completion_tokens": 500000}}
        r = mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         transport=transport)
        self.assertEqual(r["cost_cny"], 0.0)
        r = mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         sensitive=True, transport=transport)
        self.assertEqual(r["cost_cny"], 6.0)
        self.assertTrue(r["cost_known"])
        pool = mp.public_pool(self.root)
        main = [e for e in pool["entries"] if e["kind"] == "main"][0]
        self.assertEqual(main["usage_today"]["cost_cny"], 6.0)
        self.assertEqual(mp.compute_cost_cny(
            {"kind": "main"}, 100, 100), None)

    def test_sensitive_by_task(self):
        self.assertTrue(mp.task_sensitive("整理客户合同台账")["sensitive"])
        self.assertFalse(mp.task_sensitive("写一首诗")["sensitive"])
        self.assertTrue(mp.task_sensitive("写诗", explicit=True)["sensitive"])
        self.assertFalse(mp.task_sensitive("合同", explicit=False)["sensitive"])

    def test_deerflow_usage_metadata(self):
        summary, usage = deerflow_adapter._extract_result({"messages": [
            {"type": "ai", "content": "a",
             "usage_metadata": {"input_tokens": 10, "output_tokens": 5,
                                "total_tokens": 15}},
            {"type": "ai", "content": "done",
             "usage_metadata": {"input_tokens": 3, "output_tokens": 2,
                                "total_tokens": 4}}]})
        self.assertEqual(summary, "done")
        self.assertEqual(usage["input_tokens"], 13)
        self.assertEqual(usage["output_tokens"], 7)
        self.assertEqual(usage["total_tokens"], 20)


class McpV170Test(unittest.TestCase):
    def test_catalog_versions_locked_and_new_entries(self):
        for srv in integrations.MCP_CURATED:
            pkg = integrations._mcp_package(srv)
            self.assertTrue(pkg["version"], srv["id"])
            self.assertNotEqual(pkg["version"], "latest", srv["id"])
        ids = {s["id"] for s in integrations.MCP_CURATED}
        self.assertIn("io.github/bytebase.dbhub", ids)
        self.assertIn("com.baidu/baidu-map-mcp", ids)

    def test_safety_args_really_dispatched(self):
        root = Path(tempfile.mkdtemp())
        mongo = integrations.catalog_server(
            root, "io.github/mongodb-js.mongodb-mcp-server") \
            if any(s["id"] == "io.github/mongodb-js.mongodb-mcp-server"
                   for s in integrations.MCP_CURATED) else None
        if mongo is None:
            mongo = [s for s in integrations.MCP_CURATED
                     if "mongodb" in s["id"]][0]
        cmd, spec = integrations.mcp_launch_command(mongo, {})
        self.assertIn("--readOnly", cmd)
        self.assertNotIn("latest", spec)
        dbhub = integrations.catalog_server(root, "io.github/bytebase.dbhub")
        cmd, spec = integrations.mcp_launch_command(dbhub, {})
        self.assertEqual(spec, "@bytebase/dbhub@2.9.0")
        self.assertIn("stdio", cmd)
        baidu = integrations.catalog_server(root, "com.baidu/baidu-map-mcp")
        env_names = [e["name"] for e in
                     integrations._mcp_package(baidu)["environmentVariables"]]
        self.assertIn("BAIDU_MAP_API_KEY", env_names)

    def test_installed_artifact_verification(self):
        target = Path(tempfile.mkdtemp())
        pkgdir = target / "node_modules" / "@bytebase" / "dbhub"
        pkgdir.mkdir(parents=True)
        (pkgdir / "package.json").write_text(json.dumps(
            {"name": "@bytebase/dbhub", "version": "2.9.0"}))
        pkg = {"registryType": "npm", "identifier": "@bytebase/dbhub"}
        ok, _ = integrations._verify_installed_artifact(target, pkg, "2.9.0")
        self.assertTrue(ok)
        ok, note = integrations._verify_installed_artifact(target, pkg, "9.9.9")
        self.assertFalse(ok)
        self.assertIn("不一致", note)

    def test_agpl_not_auto_and_capability_packs(self):
        src = (ROOT / "app/autoinstall.py").read_text()
        self.assertIn('"AGPL", "GPL"', src)
        packs = {p["id"]: p for p in capabilities.CAPABILITY_PACKS} \
            if hasattr(capabilities, "CAPABILITY_PACKS") else {}
        if packs:
            self.assertIn("pypdf", json.dumps(packs["pdf-toolkit"],
                                               ensure_ascii=False))
            self.assertIn("pptx-toolkit", packs)
            self.assertIn("xlsx-toolkit", packs)

    def test_deerflow_registration_no_plaintext_secret(self):
        home = Path(tempfile.mkdtemp())
        out = deerflow_adapter.write_extensions_config(home, {
            "mcp_registrations": [{
                "id": "io.github/bytebase.dbhub", "name": "DBHub",
                "command": ["npx", "-y", "@bytebase/dbhub@2.9.0"],
                "env": {"DBHUB_DSN": "postgres://secret-value"},
                "probe_ok": True}]})
        text = (home / "extensions_config.json").read_text()
        self.assertNotIn("secret-value", text)
        self.assertIn("$MLA_MCP_", text)
        self.assertTrue(any("secret-value" in v
                            for v in out["env"].values()))


class UpdaterV170Test(unittest.TestCase):
    def test_checksum_formats(self):
        digest = "a" * 64
        asset = {"name": "智能办公室Agent-Windows便携版-v1.7.0.zip",
                 "digest": "SHA256: " + digest.upper()}
        self.assertEqual(updater._asset_checksum({}, asset), digest)
        asset = {"name": "pkg-v1.7.0.zip"}
        body = f"- pkg-v1.7.0.zip（123 字节）\n  SHA256: {digest}"
        self.assertEqual(
            updater._asset_checksum({"body": body}, asset), digest)
        body = f"{digest}  pkg-v1.7.0.zip"
        self.assertEqual(
            updater._asset_checksum({"body": body}, asset), digest)

    def test_redirect_strips_auth_cross_host(self):
        handler = updater._StripTokenRedirect()
        req = urllib.request.Request(
            "https://api.github.com/repos/x/y/releases/assets/1",
            headers={"Authorization": "Bearer secret"})
        new = handler.redirect_request(
            req, None, 302, "Found", {},
            "https://objects.githubusercontent.com/file.zip")
        self.assertFalse(new.has_header("Authorization"))
        with self.assertRaises(ValidationError):
            handler.redirect_request(
                req, None, 302, "Found", {}, "https://evil.example/x")

    def test_tier_classification_and_hot_request(self):
        self.assertEqual(updater.classify_tier(
            ["_internal/app/server.py", "_internal/static/app.js"]), "A")
        self.assertEqual(updater.classify_tier(
            ["_internal/app/server.py", "智能办公室Agent.exe"]), "B")
        root = Path(tempfile.mkdtemp())
        (root / "update-pending.json").write_text(json.dumps(
            {"version": "v1.7.1", "tier": "A"}))
        out = updater.request_hot_upgrade(root, root=root)
        self.assertTrue(out["ok"])
        self.assertTrue((root / "update-hot-request.json").is_file())
        (root / "update-pending.json").write_text(json.dumps(
            {"version": "v1.7.1", "tier": "B"}))
        with self.assertRaises(ValidationError):
            updater.request_hot_upgrade(root, root=root)

    def test_zip_limits_and_case_collision(self):
        root = Path(tempfile.mkdtemp())
        zpath = root / "bad.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("pkg/Data/x.txt", "a")
            z.writestr("pkg/data/x.txt", "b")
        with self.assertRaises(ValidationError):
            updater.safe_extract(zpath, root / "out")
        with mock.patch.object(updater, "MAX_ZIP_ENTRIES", 1):
            zpath2 = root / "many.zip"
            with zipfile.ZipFile(zpath2, "w") as z:
                z.writestr("pkg/a.txt", "a")
                z.writestr("pkg/b.txt", "b")
            with self.assertRaises(ValidationError):
                updater.safe_extract(zpath2, root / "out2")

    def test_stats_success_rate(self):
        root = Path(tempfile.mkdtemp())
        updater.record_update_stat(root, True, "v1.7.0", hot=False)
        stats = updater.record_update_stat(root, True, "v1.7.1", hot=True)
        self.assertEqual(stats["success_rate"], 100)
        self.assertEqual(stats["hot_successes"], 1)
        self.assertIn("100%", stats["success_rate_label"])

    def test_version_mismatch_asset_rejected(self):
        release = {"tag_name": "v1.7.0", "body": "SHA256: " + "b" * 64,
                   "assets": [{"name": "Agent-Windows-v1.6.9.zip",
                               "size": 1,
                               "browser_download_url":
                                   "https://github.com/x/y.zip"}]}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        root = Path(tempfile.mkdtemp())
        updater.save_config(root, {"repo": "ckck321/smart-office-agent"})
        out = updater.check_update(
            root, opener=lambda req, timeout=30: Resp(
                json.dumps(release).encode()))
        self.assertFalse(out["can_install"])
        self.assertIn("不一致", out["install_blocker"])


class UiAndStartupV170Test(unittest.TestCase):
    def test_version_and_ui_fixes(self):
        self.assertEqual(VERSION, "1.7.2")
        js = (ROOT / "static/app.js").read_text()
        html = (ROOT / "static/index.html").read_text()
        css = (ROOT / "static/style.css").read_text()
        self.assertEqual(js.count('$("#btn-update-token-link")'), 1)
        self.assertNotIn('">\" + icon("mic") + " 语音说流程', js)
        self.assertIn('value="amd"', html)
        self.assertIn("dispatch-sensitive", js)
        self.assertIn("dispatch-actions-sticky", css)
        self.assertIn("hot-apply", js)
        self.assertIn("update-stats-line", html)
        self.assertIn("非对话", js)
        self.assertIn("price_input_cny_per_m", html)

    def test_vbs_and_bundled_wheels(self):
        build = (ROOT / "packaging/build_portable.py").read_text()
        self.assertIn("utf-16-le", build)
        self.assertIn("pypdf-7.4.2", build)
        self.assertIn("openpyxl-3.1.5", build)
        self.assertIn("50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7",
                      build)

    def test_startup_gates_present(self):
        store = (ROOT / "app/store.py").read_text()
        server = (ROOT / "app/server.py").read_text()
        self.assertIn("_migration_lock_for", store)
        self.assertIn("_line_schema_ready", store)
        self.assertIn("_store_init_started", server)
        self.assertIn("begin_store_init", server)


if __name__ == "__main__":
    unittest.main()
