"""v1.5.7 模型自动调配：模型列表拉取/解析、按任务类型调配、
敏感隔离、手动锁定、失败切换备用模型、前端接线。"""
import tempfile
import unittest
from pathlib import Path

from app import model_pool as mp
from app.errors import ValidationError

ROOT = Path(__file__).resolve().parent.parent

AMD_MODELS = {"data": [
    {"id": "DeepSeek-V4-Flash", "owned_by": "amd", "created": 1},
    {"id": "DeepSeek-V4-Pro", "owned_by": "amd"},
    {"id": "Qwen3-Coder-480B", "owned_by": "amd"},
    {"id": "Qwen3-VL-235B", "owned_by": "amd"},
    {"id": "GLM-4.6", "owned_by": "amd"},
    {"id": "text-embedding-3", "owned_by": "amd"},
]}


def ok_transport(calls):
    def transport(entry, payload):
        calls.append((entry["name"], payload["model"]))
        return 200, {"choices": [{"message": {"content": "就绪"}}],
                     "usage": {"total_tokens": 9}}
    return transport


class DispatchCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        mp.save_entry(self.root, {
            "name": "AMD Radeon Cloud · Token Factory", "kind": "free",
            "provider_key": "amd_radeon",
            "base_url": "https://developer.amd.com.cn/radeon/api/v1",
            "model": "DeepSeek-V4-Flash", "api_key": "rc-test-123456",
            "priority": 10})
        mp.save_entry(self.root, {
            "name": "DeepSeek 主力", "kind": "main",
            "base_url": "https://api.deepseek.com", "model": "deepseek-flash",
            "api_key": "sk-test-123456", "priority": 999})
        pool = mp.public_pool(self.root)
        self.amd_id = pool["entries"][0]["id"]
        self.main_id = pool["entries"][1]["id"]

    def fetch_amd(self):
        return mp.fetch_models(
            self.root, self.amd_id,
            transport=lambda entry, url: (200, AMD_MODELS))


class TestModelsFetch(DispatchCase):
    def test_parse_openai_payload(self):
        models = mp.parse_models_payload(AMD_MODELS)
        self.assertEqual(len(models), 6)
        self.assertEqual(models[0]["id"], "DeepSeek-V4-Flash")
        self.assertEqual(models[0]["owned_by"], "amd")
        # 其它兼容形态
        self.assertEqual(
            [m["id"] for m in mp.parse_models_payload(
                {"models": [{"name": "a"}, "b", {"id": "a"}]})],
            ["a", "b"])
        self.assertEqual(mp.parse_models_payload({"data": []}), [])
        self.assertEqual(mp.parse_models_payload(None), [])

    def test_fetch_caches_and_public_view(self):
        seen = {}

        def transport(entry, url):
            seen["url"] = url
            seen["key"] = entry["api_key"]
            return 200, AMD_MODELS
        pool = mp.fetch_models(self.root, self.amd_id, transport=transport)
        self.assertEqual(
            seen["url"],
            "https://developer.amd.com.cn/radeon/api/v1/models")
        self.assertEqual(pool["fetched_models_count"], 6)
        amd = pool["entries"][0]
        self.assertEqual(amd["models_count"], 6)
        self.assertTrue(amd["models_fetched_at"])
        self.assertEqual(amd["models_error"], "")
        self.assertIn("Qwen3-Coder-480B",
                      [m["id"] for m in amd["available_models"]])
        # 公开视图不泄露 Key
        self.assertNotIn("123456", amd["api_key_masked"])

    def test_fetch_failure_honest_and_keeps_cache(self):
        self.fetch_amd()
        with self.assertRaises(ValidationError) as ctx:
            mp.fetch_models(self.root, self.amd_id,
                            transport=lambda e, u: (401, {}))
        self.assertIn("401", str(ctx.exception))
        amd = mp.public_pool(self.root)["entries"][0]
        self.assertEqual(amd["models_count"], 6)  # 旧缓存保留
        self.assertIn("401", amd["models_error"])
        with self.assertRaises(ValidationError):
            mp.fetch_models(self.root, self.amd_id,
                            transport=lambda e, u: (200, {"data": []}))
        def boom(entry, url):
            raise ConnectionError("timeout")
        with self.assertRaises(ValidationError) as ctx:
            mp.fetch_models(self.root, self.amd_id, transport=boom)
        self.assertIn("网络错误", str(ctx.exception))

    def test_fetch_unknown_entry(self):
        with self.assertRaises(ValidationError):
            mp.fetch_models(self.root, "nope",
                            transport=lambda e, u: (200, AMD_MODELS))


class TestDispatchRules(DispatchCase):
    def test_auto_dispatch_default_on(self):
        pool = mp.public_pool(self.root)
        self.assertTrue(pool["settings"]["auto_dispatch"])

    def test_simple_task_cheap_fast_free(self):
        self.fetch_amd()
        plan = mp.dispatch_plan(self.root, text="把这段话翻译成英文")
        first = plan["attempts"][0]
        self.assertEqual(plan["category"], "simple")
        self.assertEqual(first["name"], "AMD Radeon Cloud · Token Factory")
        self.assertEqual(first["model"], "DeepSeek-V4-Flash")
        self.assertIn("简单任务", first["reason"])
        # 主力兜底在尝试链里；嵌入模型不参与调配
        self.assertTrue(any(a["kind"] == "main"
                            for a in plan["attempts"]))
        self.assertNotIn("text-embedding-3",
                         [a["model"] for a in plan["attempts"]])
        # 预览不含 Key
        self.assertNotIn("api_key", first)

    def test_complex_task_strong_model(self):
        self.fetch_amd()
        plan = mp.dispatch_plan(
            self.root, text="深度分析竞品策略并做全面市场调研评估")
        first = plan["attempts"][0]
        self.assertEqual(plan["category"], "complex")
        self.assertNotEqual(first["model"], "DeepSeek-V4-Flash")
        self.assertIn(first["model"], ("DeepSeek-V4-Pro", "GLM-4.6",
                                       "Qwen3-Coder-480B",
                                       "Qwen3-VL-235B"))
        self.assertIn("强模型", first["reason"])

    def test_code_document_video_categories(self):
        self.fetch_amd()
        code = mp.dispatch_plan(self.root, text="写一个 Python 爬虫代码并调试 bug")
        self.assertEqual(code["category"], "code")
        self.assertEqual(code["attempts"][0]["model"], "Qwen3-Coder-480B")
        video = mp.dispatch_plan(self.root, text="做一条短视频，分镜和字幕配音")
        self.assertEqual(video["category"], "video")
        self.assertEqual(video["attempts"][0]["model"], "Qwen3-VL-235B")
        doc = mp.dispatch_plan(self.root, text="写一份投标方案书文档")
        self.assertEqual(doc["category"], "document")
        self.assertNotEqual(doc["attempts"][0]["model"],
                            "DeepSeek-V4-Flash")

    def test_sensitive_only_main_even_with_dispatch_and_lock(self):
        self.fetch_amd()
        mp.set_locked_model(self.root, self.amd_id, "DeepSeek-V4-Pro")
        plan = mp.dispatch_plan(self.root, sensitive=True,
                                text="深度分析机密合同")
        self.assertTrue(plan["attempts"])
        self.assertTrue(all(a["kind"] == "main"
                            for a in plan["attempts"]))
        calls = []
        r = mp.call_chat(self.root, [{"role": "user", "content": "机密"}],
                         sensitive=True, task_text="深度分析机密合同",
                         transport=ok_transport(calls))
        self.assertEqual(calls, [("DeepSeek 主力", "deepseek-flash")])
        self.assertIn("敏感任务只走主力", r["dispatch_reason"])

    def test_locked_model_not_auto_changed(self):
        self.fetch_amd()
        mp.set_locked_model(self.root, self.amd_id, "GLM-4.6")
        for text in ("翻译一下", "深度分析竞品策略"):
            plan = mp.dispatch_plan(self.root, text=text)
            self.assertEqual(plan["attempts"][0]["model"], "GLM-4.6")
            self.assertTrue(plan["attempts"][0]["locked"])
            self.assertIn("手动锁定", plan["attempts"][0]["reason"])
        # 解锁恢复自动调配
        mp.set_locked_model(self.root, self.amd_id, "")
        plan = mp.dispatch_plan(self.root, text="翻译一下")
        self.assertEqual(plan["attempts"][0]["model"], "DeepSeek-V4-Flash")

    def test_auto_dispatch_off_uses_configured(self):
        self.fetch_amd()
        mp.save_settings(self.root, {"auto_dispatch": False})
        plan = mp.dispatch_plan(self.root, text="深度分析竞品策略")
        self.assertFalse(plan["auto_dispatch"])
        self.assertEqual(plan["attempts"][0]["model"], "DeepSeek-V4-Flash")
        self.assertIn("自动调配已关闭", plan["attempts"][0]["reason"])

    def test_classify_and_score_units(self):
        self.assertEqual(mp.classify_task("翻译")["category"], "simple")
        self.assertEqual(mp.classify_task("写代码调试")["category"], "code")
        fast, _ = mp.score_model("DeepSeek-V4-Flash", "simple", "simple")
        strong, _ = mp.score_model("DeepSeek-V4-Pro", "simple", "simple")
        self.assertGreater(fast, strong)
        fast2, _ = mp.score_model("DeepSeek-V4-Flash", "complex", "complex")
        strong2, _ = mp.score_model("DeepSeek-V4-Pro", "complex", "complex")
        self.assertGreater(strong2, fast2)


class TestDispatchExecution(DispatchCase):
    def test_call_chat_records_actual_model_and_reason(self):
        self.fetch_amd()
        calls = []
        r = mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         purpose="连通性测试", task_text="翻译一下",
                         transport=ok_transport(calls))
        self.assertEqual(r["model"], "DeepSeek-V4-Flash")
        self.assertEqual(r["category"], "simple")
        self.assertIn("自动调配", r["dispatch_reason"])
        pool = mp.public_pool(self.root)
        self.assertEqual(pool["last_dispatch"]["model"],
                         "DeepSeek-V4-Flash")
        self.assertTrue(any("DeepSeek-V4-Flash" in e["detail"]
                            and "调配" in e["detail"]
                            for e in pool["events"]))

    def test_failure_switches_backup_model_then_main(self):
        self.fetch_amd()
        calls = []

        def transport(entry, payload):
            calls.append((entry["name"], payload["model"]))
            if entry["kind"] == "free":
                return 429, {"error": "rate limited"}
            return 200, {"choices": [{"message": {"content": "主力"}}],
                         "usage": {"total_tokens": 3}}
        r = mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         task_text="翻译一下", transport=transport)
        self.assertEqual(r["entry_name"], "DeepSeek 主力")
        # 先在 AMD 内切换备用模型，再切主力
        self.assertGreaterEqual(len([c for c in calls
                                     if c[0].startswith("AMD")]), 2)
        self.assertTrue(r["switches"])
        self.assertIn("限速", r["switches"][0]["reason"])

    def test_locked_failure_switches_with_note(self):
        self.fetch_amd()
        mp.set_locked_model(self.root, self.amd_id, "GLM-4.6")

        def transport(entry, payload):
            if payload["model"] == "GLM-4.6":
                return 503, {"error": "down"}
            return 200, {"choices": [{"message": {"content": "ok"}}],
                         "usage": {"total_tokens": 3}}
        r = mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         task_text="翻译一下", transport=transport)
        self.assertNotEqual(r["model"], "GLM-4.6")
        self.assertIn("已锁定模型失败", r["switches"][0]["reason"])

    def test_candidates_carry_model_and_reason(self):
        self.fetch_amd()
        cands = mp.candidates(self.root, task_text="写代码调试 bug")
        self.assertEqual(cands[0]["model"], "Qwen3-Coder-480B")
        self.assertIn("代码任务", cands[0]["reason"])
        chosen = mp.select_entry(self.root, purpose="岗位生成")
        self.assertIn("model", chosen)
        self.assertIn("reason", chosen)


class TestFrontendWiring(unittest.TestCase):
    def test_model_pool_dispatch_ui(self):
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        css = (ROOT / "static/style.css").read_text(encoding="utf-8")
        for token in ('id="pool-auto-dispatch"',
                      'id="model-pool-last-dispatch"',
                      'id="pool-test-category"', "模型自动调配",
                      "保存后自动拉取可用模型"):
            self.assertIn(token, html)
        for token in ("refresh-models", "data-pool-refresh",
                      "data-pool-lock", "/lock", "auto_dispatch",
                      "available_models", "models_count", "locked_model",
                      "last_dispatch", "dispatch_reason",
                      "refreshPoolModels", "poolAutoRefreshTried",
                      "model_dispatch"):
            self.assertIn(token, js)
        self.assertIn(".pool-entry-card", css)
        self.assertIn(".pool-dispatch-panel", css)

    def test_server_routes_and_task_record(self):
        server = (ROOT / "app/server.py").read_text(encoding="utf-8")
        for token in ("refresh-models", "set_locked_model",
                      "record_model_dispatch", "model_dispatch",
                      "pool_task_text"):
            self.assertIn(token, server)
        tasks = (ROOT / "app/tasks.py").read_text(encoding="utf-8")
        self.assertIn("def record_model_dispatch", tasks)
        store = (ROOT / "app/store.py").read_text(encoding="utf-8")
        self.assertIn("model_dispatch", store)


if __name__ == "__main__":
    unittest.main()
