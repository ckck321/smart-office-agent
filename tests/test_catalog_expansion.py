"""目录扩充：完整性/匹配/安装状态/自动推荐。"""
import tempfile
import unittest
from collections import Counter

from app import autoinstall, capabilities as cap, integrations as integ


class CatalogExpansionTest(unittest.TestCase):
    def test_pack_counts_and_categories(self):
        self.assertEqual(len(cap.CATALOG), 120)
        counts = Counter(p["category"] for p in cap.CATALOG)
        self.assertEqual(counts["office"], 8)
        self.assertEqual(counts["video"], 14)
        self.assertEqual(counts["docs"], 15)
        cat_ids = {c for c, _ in cap.CATEGORIES}
        self.assertTrue(set(counts) <= cat_ids)

    def test_pack_integrity(self):
        ids = [p["id"] for p in cap.CATALOG]
        self.assertEqual(len(ids), len(set(ids)))
        for p in cap.CATALOG:
            self.assertTrue(p["license"], p["id"])
            self.assertTrue(p["source_url"].startswith("http"), p["id"])
            self.assertTrue(p["keywords"].strip(), p["id"])
            self.assertTrue(p["roles"], p["id"])
            self.assertIn(p["tier"], ("knowledge", "tool", "heavy"))
            five = p["skill_five"]
            for key in ("professional_knowledge", "tool_skills",
                        "deliverable_template", "quality_checklist",
                        "pitfalls"):
                self.assertTrue(five[key], (p["id"], key))
            if p["tier"] == "tool" and p["builtin"] and p["id"] not in (
                    "electron", "capacitor"):  # 存量 npm 型工具包
                self.assertTrue(p["pip"] or p["import_name"], p["id"])

    def test_pack_matching_new_domains(self):
        root = tempfile.mkdtemp()
        cases = {
            "做配电潮流计算和楼宇BACnet读点": {"pandapower", "bacpypes3"},
            "公司档案全文检索和数据看板图表": {"paperless-ngx", "echarts"},
            "投标述标PPT和报价单转PDF": {"pptxgenjs", "weasyprint"},
            "录屏直播和镜头切分": {"obs-studio", "pyscenedetect"},
            "西门子S7采集和组态监控画面": {"python-snap7", "fuxa-scada"},
        }
        for text, expected in cases.items():
            got = {r["pack_id"]
                   for r in cap.recommend(root, text)["recommendations"]}
            self.assertTrue(expected <= got, (text, got))

    def test_pack_install_status_honest(self):
        root = tempfile.mkdtemp()
        for pid in ("pandapower", "duckdb", "openscad", "zephyr-rtos"):
            pack = cap.get_pack(root, pid)
            st = cap.install_status(root, pack)
            self.assertIn(st["status"],
                          ("installed", "not_installed", "guide",
                           "builtin", "ready"), pid)

    def test_mcp_counts_and_categories(self):
        self.assertEqual(len(integ.MCP_CURATED), 40)
        counts = Counter(s["category"] for s in integ.MCP_CURATED)
        self.assertEqual(counts["通用办公"], 12)
        self.assertEqual(counts["搜索研究"], 7)
        self.assertEqual(counts["数据库"], 6)
        self.assertEqual(len(integ.MCP_CATEGORIES), 8)

    def test_mcp_integrity(self):
        ids = [s["id"] for s in integ.MCP_CURATED]
        self.assertEqual(len(ids), len(set(ids)))
        for s in integ.MCP_CURATED:
            self.assertTrue(s["license"], s["id"])
            self.assertTrue(s["repository_url"].startswith("http"), s["id"])
            self.assertTrue(s["permissions"], s["id"])
            self.assertIn(s["risk_level"], ("low", "medium", "high"))
            self.assertTrue(s["category"] and s["keywords"], s["id"])
            self.assertTrue(s["roles"], s["id"])
            pkg = s["packages"][0]
            self.assertIn(pkg["registryType"], ("npm", "pypi"))
            self.assertTrue(pkg["identifier"], s["id"])
            for env in pkg["environmentVariables"]:
                self.assertTrue(env["name"], s["id"])

    def test_mcp_search_chinese_and_category(self):
        root = tempfile.mkdtemp()
        names = [s["name"] for s in
                 integ.mcp_search(root, "飞书", online=False)["servers"]]
        self.assertTrue(any("飞书" in n for n in names))
        names = [s["name"] for s in
                 integ.mcp_search(root, "数据库", online=False)["servers"]]
        self.assertGreaterEqual(len(names), 5)

    def test_mcp_auto_recommend_new(self):
        got = {r["server_id"] for r in autoinstall.recommend_mcp(
            "飞书日历和Excel台账，查天气安排施工")}
        self.assertIn("com.larksuite/lark-mcp", got)
        self.assertIn("io.github/haris-musa.excel-mcp-server", got)
        self.assertIn("io.github/weather-mcp.weather-mcp", got)
        for r in autoinstall.recommend_mcp("飞书消息通知"):
            if r["risk_level"] != "low":
                self.assertFalse(r["auto"])


if __name__ == "__main__":
    unittest.main()
