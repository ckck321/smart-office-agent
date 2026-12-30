import tempfile
import unittest
from pathlib import Path

from app import model_pool as mp
from app.errors import ValidationError


def ok_transport(calls):
    def transport(entry, payload):
        calls.append(entry["name"])
        return 200, {"choices": [{"message": {"content": "就绪"}}],
                     "usage": {"total_tokens": 12}}
    return transport


class ModelPoolTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        mp.save_entry(self.root, {
            "name": "免费A", "kind": "free", "provider_key": "zhipu",
            "base_url": "https://a.example/v1", "model": "m-a",
            "api_key": "key-a-123456", "priority": 10,
            "daily_request_cap": 2})
        mp.save_entry(self.root, {
            "name": "免费B", "kind": "free",
            "base_url": "https://b.example/v1", "model": "m-b",
            "api_key": "key-b-123456", "priority": 20})
        mp.save_entry(self.root, {
            "name": "主力", "kind": "main",
            "base_url": "https://main.example/v1", "model": "m-main",
            "api_key": "key-main-123456", "priority": 999})

    def test_catalog_has_register_guidance_and_amd_first(self):
        pool = mp.public_pool(self.root)
        self.assertEqual(pool["catalog"][0]["key"], "amd_radeon")
        for item in pool["catalog"]:
            self.assertTrue(item["register_url"].startswith("https://"))
            self.assertGreaterEqual(len(item["steps"]), 3)
            self.assertTrue(item["quota"] and item["data_policy"])
            self.assertTrue(item["verified_date"])
        zhipu = [c for c in pool["catalog"] if c["key"] == "zhipu"][0]
        self.assertEqual(zhipu["status"], "已填 Key")
        amd = pool["catalog"][0]
        self.assertEqual(amd["status"], "未注册")
        self.assertIn("rc-", " ".join(amd["steps"]))
        # 公开视图不泄露 Key 明文
        for e in pool["entries"]:
            self.assertNotIn("123456", e["api_key_masked"])

    def test_free_first_priority(self):
        calls = []
        r = mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         transport=ok_transport(calls))
        self.assertEqual(calls, ["免费A"])
        self.assertEqual(r["entry_name"], "免费A")
        self.assertEqual(r["switches"], [])

    def test_quota_exhausted_switches(self):
        calls = []
        for _ in range(2):
            mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         transport=ok_transport(calls))
        r = mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         transport=ok_transport(calls))
        self.assertEqual(r["entry_name"], "免费B")
        self.assertEqual(len(r["switches"]), 1)
        self.assertIn("上限", r["switches"][0]["reason"])

    def test_rate_limit_switches_to_main(self):
        def transport(entry, payload):
            if entry["kind"] == "free":
                return 429, {"error": "rate limited"}
            return 200, {"choices": [{"message": {"content": "主力回复"}}],
                         "usage": {"total_tokens": 5}}
        r = mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         transport=transport)
        self.assertEqual(r["entry_name"], "主力")
        self.assertEqual(len(r["switches"]), 2)
        events = mp.public_pool(self.root)["events"]
        self.assertTrue(any("限速" in e["detail"] for e in events))

    def test_sensitive_only_main(self):
        calls = []
        r = mp.call_chat(self.root, [{"role": "user", "content": "机密"}],
                         sensitive=True, transport=ok_transport(calls))
        self.assertEqual(calls, ["主力"])
        self.assertEqual(r["kind"], "main")

    def test_sensitive_without_main_fails_clearly(self):
        root = Path(tempfile.mkdtemp())
        mp.save_entry(root, {
            "name": "只有免费", "kind": "free",
            "base_url": "https://a.example/v1", "model": "m",
            "api_key": "key-123456", "priority": 10})
        with self.assertRaises(ValidationError) as ctx:
            mp.call_chat(root, [{"role": "user", "content": "机密"}],
                         sensitive=True, transport=ok_transport([]))
        self.assertIn("主力", str(ctx.exception))

    def test_usage_accounting(self):
        mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                     transport=ok_transport([]))
        pool = mp.public_pool(self.root)
        a = [e for e in pool["entries"] if e["name"] == "免费A"][0]
        self.assertEqual(a["usage_today"]["requests"], 1)
        self.assertEqual(a["usage_today"]["tokens"], 12)
        self.assertEqual(a["remaining_requests_est"], 1)

    def test_all_fail_raises_with_detail(self):
        def transport(entry, payload):
            return 402, {"error": "no balance"}
        with self.assertRaises(ValidationError) as ctx:
            mp.call_chat(self.root, [{"role": "user", "content": "hi"}],
                         transport=transport)
        self.assertIn("全部不可用", str(ctx.exception))

    def test_select_entry_sensitive(self):
        self.assertEqual(mp.select_entry(self.root)["name"], "免费A")
        self.assertEqual(
            mp.select_entry(self.root, sensitive=True)["name"], "主力")


if __name__ == "__main__":
    unittest.main()


class ExpertFixTest(unittest.TestCase):
    def test_sensitive_never_free_even_if_checked(self):
        root = Path(tempfile.mkdtemp())
        mp.save_entry(root, {
            "name": "免费", "kind": "free", "allow_sensitive": True,
            "base_url": "https://a.example/v1", "model": "m",
            "api_key": "key-123456", "priority": 10})
        mp.save_entry(root, {
            "name": "主力", "kind": "main",
            "base_url": "https://main.example/v1", "model": "m2",
            "api_key": "key-654321", "priority": 999})
        calls = []
        mp.call_chat(root, [{"role": "user", "content": "机密"}],
                     sensitive=True, transport=ok_transport(calls))
        self.assertEqual(calls, ["主力"])
        self.assertEqual(
            [c["name"] for c in mp.candidates(root, sensitive=True)],
            ["主力"])

    def test_http_public_url_rejected_and_bad_number(self):
        root = Path(tempfile.mkdtemp())
        with self.assertRaises(ValidationError):
            mp.save_entry(root, {
                "name": "x", "kind": "free",
                "base_url": "http://evil.example/v1", "model": "m",
                "api_key": "key-123456"})
        with self.assertRaises(ValidationError):
            mp.save_entry(root, {
                "name": "x", "kind": "free", "priority": "abc",
                "base_url": "https://a.example/v1", "model": "m",
                "api_key": "key-123456"})

    def test_400_does_not_switch(self):
        root = Path(tempfile.mkdtemp())
        mp.save_entry(root, {
            "name": "免费A", "kind": "free",
            "base_url": "https://a.example/v1", "model": "bad",
            "api_key": "key-123456", "priority": 10})
        mp.save_entry(root, {
            "name": "主力", "kind": "main",
            "base_url": "https://main.example/v1", "model": "m2",
            "api_key": "key-654321", "priority": 999})
        calls = []

        def transport(entry, payload):
            calls.append(entry["name"])
            return 400, {"error": "bad model"}
        with self.assertRaises(ValidationError):
            mp.call_chat(root, [{"role": "user", "content": "hi"}],
                         transport=transport)
        self.assertEqual(calls, ["免费A"])
